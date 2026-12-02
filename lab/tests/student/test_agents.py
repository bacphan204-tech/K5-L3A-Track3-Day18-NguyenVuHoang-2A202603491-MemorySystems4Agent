from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_advanced import AdvancedAgent
from agent_baseline import BaselineAgent
from config import load_config
from memory_store import CompactMemoryManager, UserProfileStore


def make_config(tmp_path: Path):
    return replace(
        load_config(tmp_path),
        state_dir=tmp_path / "agents",
        compact_threshold_tokens=70,
        compact_keep_messages=2,
    )


def test_user_markdown_read_write_edit(tmp_path: Path) -> None:
    store = UserProfileStore(tmp_path / "profiles")
    assert store.read_text("user-a") == ""
    profile_path = store.write_text("user-a", "Hội An, Hội An")
    store.write_text("user-b", "Quy Nhơn")
    assert profile_path.name == "User.md"
    assert store.edit_text("user-a", "Hội An", "Đà Lạt")
    assert not store.edit_text("user-a", "Hà Nội", "Huế")
    assert UserProfileStore(store.root_dir).read_text("user-a") == "Đà Lạt, Hội An"
    assert store.read_text("user-b") == "Quy Nhơn"
    assert store.file_size("user-a") == len("Đà Lạt, Hội An".encode("utf-8"))


def test_compact_trigger(tmp_path: Path) -> None:
    config = make_config(tmp_path)
    memory = CompactMemoryManager(config.compact_threshold_tokens, config.compact_keep_messages)
    messages = ["Mình tên là Thu Hà.", *(f"Ghi chú {i}. " + "Bối cảnh kỹ thuật. " * 30 for i in range(8))]
    for message in messages:
        memory.append("active", "user", message)
    memory.append("other", "user", "Thread độc lập.")

    context = memory.context("active")
    assert context["compactions"] > 1
    assert "Thu Hà" in context["summary"]
    assert len(context["summary"]) < sum(map(len, messages[:-2]))
    assert context["messages"] == [{"role": "user", "content": message} for message in messages[-2:]]
    assert memory.context("other")["compactions"] == 0


def test_cross_session_recall(tmp_path: Path) -> None:
    config = make_config(tmp_path)
    baseline = BaselineAgent(config, force_offline=True)
    advanced = AdvancedAgent(config, force_offline=True)
    assert baseline.reply("reader", "training", "Mình tên là Thu Hà.")["mode"] == "offline"
    advanced.reply("reader", "training", "Mình tên là Thu Hà.")
    assert "Thu Hà" in baseline.reply("reader", "training", "Mình tên gì?")["response"]
    assert "Thu Hà" not in baseline.reply("reader", "new", "Mình tên gì?")["response"]
    reopened = AdvancedAgent(config, force_offline=True)
    assert "Thu Hà" in reopened.reply("reader", "new", "Mình tên gì?")["response"]
    assert "Thu Hà" not in reopened.reply("other", "new", "Mình tên gì?")["response"]


def test_compact_reduces_prompt_load_on_long_thread(tmp_path: Path) -> None:
    config = make_config(tmp_path)
    baseline = BaselineAgent(config, force_offline=True)
    advanced = AdvancedAgent(config, force_offline=True)
    for i in range(18):
        message = f"Lượt {i}. " + "Thảo luận về kiểm thử hồi quy và theo dõi độ trễ. " * 16
        for agent in (baseline, advanced):
            agent.reply("reader", "long", message)
    assert advanced.compaction_count("long") > 0
    assert 0 < advanced.prompt_token_usage("long") < baseline.prompt_token_usage("long")


def test_correction_and_noise_in_a_shared_thread_id(tmp_path: Path) -> None:
    agent = AdvancedAgent(make_config(tmp_path), force_offline=True)
    agent.reply("a", "shared", "Mình tên là Minh Châu. Mình sống ở Phan Rang.")
    agent.reply("b", "shared", "Mình tên là An. Mình sống ở Nam Định.")
    agent.reply("a", "shared", "Mình có sống ở Nam Định không?")
    agent.reply("a", "shared", "Mình không còn ở Phan Rang, giờ mình chuyển sang sống ở Bảo Lộc.")
    agent.reply("a", "shared", "Hà Nội chỉ là nơi đi công tác.")
    result_a = agent.reply("a", "check", "Mình tên gì và đang ở đâu?")["response"]
    result_b = agent.reply("b", "check", "Mình tên gì và đang ở đâu?")["response"]
    assert "Minh Châu" in result_a and "Bảo Lộc" in result_a
    assert all(location not in result_a for location in ("Nam Định", "Phan Rang", "Hà Nội"))
    assert "Nam Định" in result_b and "Bảo Lộc" not in result_b


def test_confidence_threshold_blocks_tentative_overwrite(tmp_path: Path) -> None:
    config = make_config(tmp_path)
    permissive = AdvancedAgent(replace(config, state_dir=tmp_path / "permissive", confidence_threshold=0.4), True)
    guarded = AdvancedAgent(replace(config, confidence_threshold=0.7), True)
    for agent in (permissive, guarded):
        agent.reply("reader", "train", "Mình đang sống ở Long Xuyên.")
        agent.reply("reader", "train", "Có lẽ mình ở Vị Thanh.")
    question = "Mình đang ở đâu?"
    low_threshold = permissive.reply("reader", "fresh", question)["response"]
    high_threshold = guarded.reply("reader", "fresh", question)["response"]
    print(f"Confidence 0.40 -> {low_threshold}")
    print(f"Confidence 0.70 -> {high_threshold}")
    assert "Vị Thanh" in low_threshold
    assert "Long Xuyên" in high_threshold and "Vị Thanh" not in high_threshold
    guarded.reply("reader", "confirmed", "Mình đang sống ở Vị Thanh.")
    assert "Vị Thanh" in guarded.reply("reader", "final", question)["response"]


def test_decay_retains_identity_and_refreshes_explicit_confirmation(tmp_path: Path) -> None:
    config = make_config(tmp_path)
    now = 100.0

    def clock() -> float:
        return now

    with_decay = AdvancedAgent(config, force_offline=True)
    with_decay.enable_preference_decay(10, clock=clock)
    control = AdvancedAgent(replace(config, state_dir=tmp_path / "no-decay"), force_offline=True)
    for agent in (with_decay, control):
        agent.reply("reader", "start", "Mình tên là Phương. Món ăn yêu thích là bánh đúc. Mình thích uống trà sen.")
    now = 106.0
    with_decay.reply("reader", "refresh", "Mình thích uống trà sen.")
    at_six = with_decay.reply("reader", "read", "Món ăn yêu thích của mình là gì?")["response"]
    assert "bánh đúc" in at_six

    now = 110.0
    reopened = AdvancedAgent(config, force_offline=True)
    reopened.enable_preference_decay(10, clock=clock)
    question = "Mình tên gì, đồ uống và món ăn yêu thích là gì?"
    expired = reopened.reply("reader", "at-cutoff", question)["response"]
    retained = control.reply("reader", "at-cutoff", question)["response"]
    print(f"TTL off at +10s -> {retained}")
    print(f"TTL 10s at +10s -> {expired}")
    assert "bánh đúc" in retained and "bánh đúc" not in expired
    assert "Phương" in expired and "trà sen" in expired
    now = 116.0
    assert "trà sen" not in reopened.reply("reader", "later", question)["response"]


def test_live_failure_preserves_advanced_memory_and_counters(tmp_path: Path, monkeypatch) -> None:
    class Model:
        fail = False
        messages = []

        def invoke(self, messages):
            self.messages = messages
            if self.fail:
                raise RuntimeError("Provider unavailable")
            return SimpleNamespace(content="Đã hiểu.", usage_metadata={"input_tokens": 22, "output_tokens": 3})

    model = Model()
    config = replace(make_config(tmp_path), live_mode=True)

    def build(provider_config):
        assert provider_config is config.model
        return model

    monkeypatch.setattr("agent_advanced.build_chat_model", build)
    agent = AdvancedAgent(config)
    result = agent.reply("reader", "thread", "Mình sống ở Vĩnh Long.")
    assert result["mode"] == "live"
    assert result["provider_input_tokens"] == 22 and result["provider_output_tokens"] == 3
    profile = agent.profile_store.read_text("reader")
    tokens = agent.token_usage("thread")
    compactions = agent.compaction_count("thread")

    model.fail = True
    with pytest.raises(RuntimeError, match="Provider unavailable"):
        agent.reply("reader", "thread", "Mình chuyển sang sống ở Pleiku.")
    assert agent.profile_store.read_text("reader") == profile
    assert agent.token_usage("thread") == tokens and agent.compaction_count("thread") == compactions

    model.fail = False
    agent.reply("reader", "thread", "Nhắc lại nơi ở của mình.")
    assert "Vĩnh Long" in model.messages[0][1]
    assert all("Pleiku" not in content for _, content in model.messages)


def test_zero_recent_retention_still_counts_the_current_input(tmp_path: Path) -> None:
    from memory_store import estimate_tokens

    config = replace(make_config(tmp_path), compact_threshold_tokens=1, compact_keep_messages=0)
    agent = AdvancedAgent(config, force_offline=True)
    message = "Một đoạn văn dài hơn ngưỡng kích hoạt."
    turn = agent.reply("reader", "thread", message)
    assert turn["prompt_tokens"] == estimate_tokens(message)
    assert agent.compaction_count("thread") == 1
