from __future__ import annotations

import argparse
import json
import re
from dataclasses import dataclass, replace
from pathlib import Path
from statistics import mean
from tempfile import TemporaryDirectory
from time import perf_counter
from typing import Any
from unicodedata import normalize

from tabulate import tabulate

from agent_advanced import AdvancedAgent
from agent_baseline import BaselineAgent
from config import load_config


@dataclass
class BenchmarkRow:
    agent_name: str
    agent_tokens_only: int
    prompt_tokens_processed: int
    recall_score: float
    response_quality: float
    memory_growth_bytes: int
    compactions: int


def load_conversations(path: Path) -> list[dict[str, Any]]:
    return json.loads(path.read_text(encoding="utf-8"))


def _match_fraction(answer: str, expected: list[str]) -> float:
    if not expected:
        return 0.0
    normalized_answer = normalize("NFC", answer).casefold()
    return sum(normalize("NFC", fact).casefold() in normalized_answer for fact in expected) / len(expected)


def recall_points(answer: str, expected: list[str]) -> float:
    fraction = _match_fraction(answer, expected)
    if fraction == 1:
        return 1.0
    return 0.5 if fraction > 0 else 0.0


def heuristic_quality(answer: str, expected: list[str]) -> float:
    coverage = _match_fraction(answer, expected)
    word_count = len(re.findall(r"\b\w+\b", answer))
    return 4 * coverage + (1 if coverage > 0 and 1 <= word_count <= 60 else 0)


def run_agent_benchmark(agent_name: str, agent, conversations: list[dict[str, Any]], config) -> BenchmarkRow:
    users = {conversation["user_id"] for conversation in conversations}
    initial_bytes = sum(agent.memory_file_size(user_id) for user_id in users)
    threads = []
    recalls = []
    qualities = []
    for index, conversation in enumerate(conversations):
        user_id = conversation["user_id"]
        training_thread = f"training-{index}"
        threads.append(training_thread)
        for message in conversation["turns"]:
            agent.reply(user_id, training_thread, message)
        for recall_index, recall in enumerate(conversation["recall_questions"]):
            recall_thread = f"recall-{index}-{recall_index}"
            threads.append(recall_thread)
            answer = agent.reply(user_id, recall_thread, recall["question"])["response"]
            expected = recall["expected_contains"]
            recalls.append(recall_points(answer, expected))
            qualities.append(heuristic_quality(answer, expected))
    return BenchmarkRow(
        agent_name=agent_name,
        agent_tokens_only=sum(agent.token_usage(thread) for thread in threads),
        prompt_tokens_processed=sum(agent.prompt_token_usage(thread) for thread in threads),
        recall_score=mean(recalls) if recalls else 0.0,
        response_quality=mean(qualities) if qualities else 0.0,
        memory_growth_bytes=sum(agent.memory_file_size(user_id) for user_id in users) - initial_bytes,
        compactions=sum(agent.compaction_count(thread) for thread in threads),
    )


def format_rows(rows: list[BenchmarkRow]) -> str:
    headers = [
        "Agent", "Agent tokens only", "Prompt tokens processed", "Cross-session recall",
        "Response quality", "Memory growth (bytes)", "Compactions",
    ]
    values = [
        [
            row.agent_name, row.agent_tokens_only, row.prompt_tokens_processed, row.recall_score,
            row.response_quality, row.memory_growth_bytes, row.compactions,
        ]
        for row in rows
    ]
    return tabulate(values, headers=headers, tablefmt="pipe", floatfmt=".3f")


def run_live_demo(config) -> None:
    if not config.live_mode:
        raise SystemExit("Set LLM_PROVIDER and its required configuration to run --live-demo.")
    learning = (
        "Mình tên là Mai. Mình sống ở Hà Nội.",
        "Mình không còn ở Hà Nội, giờ mình chuyển sang sống ở Hội An.",
    )
    question = "Tên mình là gì và mình đang ở đâu?"
    print(f"Provider: {config.model.provider} | Model: {config.model.model_name}")
    headers = [
        "Agent", "Mode", "Recall", "Prompt estimate (recall)", "Provider input",
        "Provider output", "Recall seconds", "Answer",
    ]
    rows = []
    with TemporaryDirectory(prefix="day18-live-") as temp:
        for agent_class in (BaselineAgent, AdvancedAgent):
            for mode in ("offline", "live"):
                agent_config = replace(config, state_dir=Path(temp) / agent_class.__name__ / mode)
                agent = agent_class(agent_config, force_offline=(mode == "offline"))
                for message in learning:
                    agent.reply("synthetic", "train", message)
                restarted = agent_class(agent_config, force_offline=(mode == "offline"))
                start = perf_counter()
                result = restarted.reply("synthetic", "recall", question)
                elapsed = perf_counter() - start
                answer = result["response"]
                rows.append([
                    agent_class.__name__, result["mode"], recall_points(answer, ["Mai", "Hội An"]),
                    result["prompt_tokens"], result.get("provider_input_tokens"),
                    result.get("provider_output_tokens"), elapsed, answer.replace("\n", " "),
                ])
    print(tabulate(rows, headers=headers, tablefmt="github", floatfmt=".3f", missingval="—"))


def main() -> None:
    config = load_config(Path(__file__).resolve().parents[2])
    suites = (
        ("Standard", "conversations.json"),
        ("Long-Context Stress", "advanced_long_context.json"),
    )
    for title, filename in suites:
        conversations = load_conversations(config.data_dir / filename)
        with TemporaryDirectory(prefix="day18-") as temp:
            state = Path(temp)
            baseline_config = replace(config, state_dir=state / "baseline")
            advanced_config = replace(config, state_dir=state / "advanced")
            rows = [
                run_agent_benchmark("Baseline", BaselineAgent(baseline_config, force_offline=True), conversations, baseline_config),
                run_agent_benchmark("Advanced", AdvancedAgent(advanced_config, force_offline=True), conversations, advanced_config),
            ]
        print(title)
        print(format_rows(rows))
        print()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run the offline Day 18 memory benchmarks.")
    parser.add_argument("--live-demo", action="store_true", help="Compare offline and configured live inference.")
    if parser.parse_args().live_demo:
        run_live_demo(load_config())
    else:
        main()
