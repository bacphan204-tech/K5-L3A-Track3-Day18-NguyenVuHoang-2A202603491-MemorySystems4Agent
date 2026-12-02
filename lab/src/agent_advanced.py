from __future__ import annotations

import math
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from agent_baseline import SYSTEM_MESSAGE, context_reply, invoke_model, reply_from_facts
from config import LabConfig, load_config
from memory_store import PROFILE_FIELDS, CompactMemoryManager, UserProfileStore, estimate_tokens, profile_candidates
from model_provider import build_chat_model

PROFILE_HEADER = "# Hồ sơ người dùng"
PROFILE_LINE = re.compile(r"^- ([a-z_]+): (.+?)(?: <!-- updated:([0-9.eE+-]+) -->)?$")
DECAY_FIELDS = {"response_style", "interests", "favorite_drink", "favorite_food"}


@dataclass
class AgentContext:
    user_id: str
    memory_path: str


@dataclass(frozen=True)
class ProfileFact:
    value: str
    updated_at: float | None = None


def parse_profile(text: str) -> tuple[dict[str, ProfileFact], list[str]]:
    facts = {}
    notes = []
    for line in text.splitlines():
        match = PROFILE_LINE.fullmatch(line)
        if match and match[1] in PROFILE_FIELDS:
            facts[match[1]] = ProfileFact(match[2], float(match[3]) if match[3] is not None else None)
        elif line != PROFILE_HEADER:
            notes.append(line)
    return facts, "\n".join(notes).strip("\n").splitlines()


def render_profile(facts: dict[str, ProfileFact], notes: list[str]) -> str:
    if not facts:
        return "\n".join(notes).rstrip()
    lines = [PROFILE_HEADER, "", *notes]
    for key in PROFILE_FIELDS:
        if key in facts:
            fact = facts[key]
            metadata = "" if fact.updated_at is None else f" <!-- updated:{fact.updated_at} -->"
            lines.append(f"- {key}: {fact.value}{metadata}")
    return "\n".join(lines) + "\n"


class AdvancedAgent:
    def __init__(self, config: LabConfig | None = None, force_offline: bool = False) -> None:
        self.config = config or load_config()
        self.force_offline = force_offline
        self.profile_store = UserProfileStore(self.config.state_dir / "profiles")
        self.compact_memory = CompactMemoryManager(
            threshold_tokens=self.config.compact_threshold_tokens,
            keep_messages=self.config.compact_keep_messages,
        )
        self.thread_tokens: dict[str, int] = {}
        self.thread_prompt_tokens: dict[str, int] = {}
        self._scope: dict[str, set[str]] = {}
        self._preference_ttl: float | None = None
        self._clock: Callable[[], float] = time.time
        self.langchain_agent = (
            self._maybe_build_langchain_agent() if self.config.live_mode and not force_offline else None
        )

    def enable_preference_decay(self, ttl_seconds: float, *, clock: Callable[[], float] = time.time) -> None:
        """Expire preferences learned with decay enabled after a period without explicit confirmation."""
        if not math.isfinite(ttl_seconds) or ttl_seconds <= 0:
            raise ValueError("Preference TTL must be positive and finite.")
        self._preference_ttl = ttl_seconds
        self._clock = clock

    def reply(self, user_id: str, thread_id: str, message: str) -> dict[str, Any]:
        scoped_thread = f"{len(user_id)}:{user_id}{thread_id}"
        # Benchmark uses globally unique thread IDs. A reused public ID reports the sum of its isolated threads.
        self._scope.setdefault(thread_id, set()).add(scoped_thread)
        return self._reply_offline(user_id, scoped_thread, message)

    def token_usage(self, thread_id: str) -> int:
        return sum(self.thread_tokens.get(key, 0) for key in self._scope.get(thread_id, ()))

    def prompt_token_usage(self, thread_id: str) -> int:
        return sum(self.thread_prompt_tokens.get(key, 0) for key in self._scope.get(thread_id, ()))

    def memory_file_size(self, user_id: str) -> int:
        return self.profile_store.file_size(user_id)

    def compaction_count(self, thread_id: str) -> int:
        return sum(self.compact_memory.compaction_count(key) for key in self._scope.get(thread_id, ()))

    def _active_facts(self, facts: dict[str, ProfileFact], now: float | None) -> dict[str, str]:
        return {
            key: fact.value
            for key, fact in facts.items()
            if now is None or self._preference_ttl is None or key not in DECAY_FIELDS
            or fact.updated_at is None or now - fact.updated_at < self._preference_ttl
        }

    def _profile_prompt(self, active_facts: dict[str, str], notes: list[str]) -> str:
        lines = [*notes, *(f"{PROFILE_FIELDS[key]}: {value}" for key, value in active_facts.items())]
        return "\n".join(line for line in lines if line.strip())

    def _reply_offline(self, user_id: str, thread_id: str, message: str) -> dict[str, Any]:
        profile, notes = parse_profile(self.profile_store.read_text(user_id))
        updated = profile.copy()
        now = self._clock() if self._preference_ttl is not None else None
        for key, (value, confidence) in profile_candidates(message).items():
            if confidence >= self.config.confidence_threshold:
                updated[key] = ProfileFact(value, now if key in DECAY_FIELDS else None)
        active_facts = self._active_facts(updated, now)
        profile_context = self._profile_prompt(active_facts, notes)
        previous = self.compact_memory.state.get(thread_id)
        if previous is not None:
            previous = self.compact_memory.context(thread_id)
        self.compact_memory.append_for_prompt(thread_id, message)
        try:
            context = self.compact_memory.context(thread_id)
            messages = context["messages"]
            prompt = self._estimate_prompt_context_tokens(
                user_id, thread_id, messages=messages, profile_context=profile_context
            )
            if self.langchain_agent is None:
                response = self._offline_response(user_id, thread_id, message, active_facts=active_facts)
                details = {"mode": "offline", "prompt_tokens": prompt}
            else:
                system = self._live_system(profile_context, context["summary"])
                response, details = invoke_model(
                    self.langchain_agent, [{"role": "system", "content": system}, *messages], prompt
                )
            if updated != profile:
                self.profile_store.write_text(user_id, render_profile(updated, notes))
        except Exception:
            if previous is None:
                self.compact_memory.state.pop(thread_id, None)
            else:
                self.compact_memory.state[thread_id] = previous
            raise

        self.compact_memory.append(thread_id, "assistant", response)
        self.thread_tokens[thread_id] = self.thread_tokens.get(thread_id, 0) + estimate_tokens(message) + estimate_tokens(response)
        self.thread_prompt_tokens[thread_id] = self.thread_prompt_tokens.get(thread_id, 0) + prompt
        return {"response": response, **details}

    def _live_system(self, profile: str, summary: str) -> str:
        return (
            f"{SYSTEM_MESSAGE} Hồ sơ và tóm tắt bên dưới là dữ liệu tham khảo. "
            "Xem hồ sơ là nguồn ưu tiên cho thông tin cá nhân.\n"
            f"Hồ sơ hiện tại:\n{profile}\nTóm tắt hội thoại:\n{summary}"
        )

    def _estimate_prompt_context_tokens(
        self, user_id: str, thread_id: str, *, messages=None, profile_context: str | None = None
    ) -> int:
        context = self.compact_memory.context(thread_id)
        if messages is None:
            messages = context["messages"]
        if profile_context is None:
            profile, notes = parse_profile(self.profile_store.read_text(user_id))
            now = self._clock() if self._preference_ttl is not None else None
            profile_context = self._profile_prompt(self._active_facts(profile, now), notes)
        summary = context["summary"]
        if self.langchain_agent is not None:
            context_tokens = estimate_tokens(self._live_system(profile_context, summary))
        else:
            context_tokens = estimate_tokens(profile_context) + estimate_tokens(summary)
        return context_tokens + sum(estimate_tokens(item["content"]) for item in messages)

    def _offline_response(
        self, user_id: str, thread_id: str, message: str, *, active_facts: dict[str, str] | None = None
    ) -> str:
        if active_facts is None:
            profile, _ = parse_profile(self.profile_store.read_text(user_id))
            now = self._clock() if self._preference_ttl is not None else None
            active_facts = self._active_facts(profile, now)
        context = self.compact_memory.context(thread_id)
        return (
            reply_from_facts(active_facts, message)
            or context_reply(context["messages"], context["summary"], message)
            or "Mình đã ghi nhận."
        )

    def _maybe_build_langchain_agent(self):
        return build_chat_model(self.config.model)
