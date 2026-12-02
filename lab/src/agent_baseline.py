from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from config import LabConfig, load_config
from memory_store import PROFILE_FIELDS, estimate_tokens, facts_from_messages, is_question
from model_provider import build_chat_model, input_tokens_from_usage, message_text
from vi_text import normalize_text, split_sentences

SYSTEM_MESSAGE = (
    "Trả lời ngắn bằng ngôn ngữ của người dùng. Dựa vào thông tin đã có trong ngữ cảnh. "
    "Nếu thiếu dữ kiện, hãy nói rõ. Ưu tiên đính chính mới nhất và tránh suy đoán."
)
RECALL_PATTERNS = {
    "name": r"\btên\b|\blà ai\b",
    "location": r"\bnơi ở\b|\bở đâu\b|\bđang sống\b|\b(?:còn|đang) ở\b",
    "profession": r"\bnghề\b|\blàm gì\b|\bcông việc\b",
    "response_style": r"\b(?:style|kiểu|cách) (?:trả lời|trình bày|giải thích)\b|\bstyle\b|\btrả lời.{0,24}thế nào\b",
    "interests": r"\bmối quan tâm\b|\bquan tâm\b|\bsở thích\b",
    "favorite_drink": r"\bđồ uống\b|\bthích uống\b",
    "favorite_food": r"\bmón ăn\b|\bthích ăn\b",
    "pet": r"\bnuôi\b|\bthú cưng\b",
}
RECALL_REQUEST = re.compile(r"\b(?:nhắc lại|nhớ lại|nhắc ngắn|tóm tắt ngắn về|kể lại)\b", re.I)
CONTEXT_WORDS = re.compile(r"\b\w{4,}\b")


@dataclass
class SessionState:
    messages: list[dict[str, str]] = field(default_factory=list)
    token_usage: int = 0
    prompt_tokens_processed: int = 0


def reply_from_facts(facts: dict[str, str], message: str) -> str | None:
    questions = [sentence for sentence in split_sentences(message) if is_question(sentence) or RECALL_REQUEST.search(sentence)]
    if not questions:
        return None
    query = " ".join(questions)
    requested = [key for key, pattern in RECALL_PATTERNS.items() if re.search(pattern, query, re.I)]
    if not requested:
        return None
    known = [f"{PROFILE_FIELDS[key]}: {facts[key]}" for key in requested if key in facts]
    missing = [PROFILE_FIELDS[key].lower() for key in requested if key not in facts]
    if missing:
        known.append("Mình chưa có thông tin về " + ", ".join(missing))
    return ". ".join(known) + "."


def context_reply(messages: list[dict[str, str]], summary: str, query: str) -> str | None:
    normalized = normalize_text(query).casefold()
    if not re.search(r"\b(?:ngữ cảnh|mẩu tin|chủ đề|bối cảnh|đoạn trước)\b", normalized):
        return None
    terms = set(CONTEXT_WORDS.findall(normalized)) - {"cảnh", "trước", "nhắc", "giúp", "mình"}
    excerpts = [line[2:] for line in summary.splitlines() if line.startswith("- ")]
    for item in messages:
        if item["role"] == "user" and item["content"] != query:
            excerpts.extend(sentence for sentence in split_sentences(item["content"]) if not is_question(sentence))
    matches = [(len(terms.intersection(CONTEXT_WORDS.findall(text.casefold()))), text) for text in excerpts]
    score, best = max(matches, key=lambda match: match[0], default=(0, ""))
    return "Nội dung liên quan mình còn nhớ: " + best if score else None


def invoke_model(model, messages: list[dict[str, str]], prompt_estimate: int) -> tuple[str, dict[str, Any]]:
    result = model.invoke([(item["role"], item["content"]) for item in messages])
    response = message_text(result).strip()
    if not response:
        raise ValueError("The live provider returned no text.")
    usage = getattr(result, "usage_metadata", None) or {}
    return response, {
        "mode": "live",
        "prompt_tokens": prompt_estimate,
        "provider_input_tokens": input_tokens_from_usage([result]),
        "provider_output_tokens": usage.get("output_tokens"),
    }


class BaselineAgent:
    def __init__(self, config: LabConfig | None = None, force_offline: bool = False) -> None:
        self.config = config or load_config()
        self.force_offline = force_offline
        self.sessions: dict[str, SessionState] = {}
        self._scope: dict[str, set[str]] = {}
        self.langchain_agent = (
            self._maybe_build_langchain_agent() if self.config.live_mode and not force_offline else None
        )

    def reply(self, user_id: str, thread_id: str, message: str) -> dict[str, Any]:
        scoped_thread = f"{len(user_id)}:{user_id}{thread_id}"
        self._scope.setdefault(thread_id, set()).add(scoped_thread)
        return self._reply_offline(scoped_thread, message)

    def token_usage(self, thread_id: str) -> int:
        return sum(self.sessions[key].token_usage for key in self._scope.get(thread_id, ()))

    def prompt_token_usage(self, thread_id: str) -> int:
        return sum(self.sessions[key].prompt_tokens_processed for key in self._scope.get(thread_id, ()))

    def compaction_count(self, thread_id: str) -> int:
        return 0

    def memory_file_size(self, user_id: str) -> int:
        return 0

    def _reply_offline(self, thread_id: str, message: str) -> dict[str, Any]:
        session = self.sessions.setdefault(thread_id, SessionState())
        messages = [*session.messages, {"role": "user", "content": message}]
        if self.langchain_agent is None:
            prompt = sum(estimate_tokens(item["content"]) for item in messages)
            response = (
                reply_from_facts(facts_from_messages(messages), message)
                or context_reply(messages, "", message)
                or "Mình đã ghi nhận trong cuộc trò chuyện này."
            )
            details = {"mode": "offline", "prompt_tokens": prompt}
        else:
            live_messages = [{"role": "system", "content": SYSTEM_MESSAGE}, *messages]
            prompt = sum(estimate_tokens(item["content"]) for item in live_messages)
            response, details = invoke_model(self.langchain_agent, live_messages, prompt)
        session.messages = [*messages, {"role": "assistant", "content": response}]
        session.token_usage += estimate_tokens(message) + estimate_tokens(response)
        session.prompt_tokens_processed += prompt
        return {"response": response, **details}

    def _maybe_build_langchain_agent(self):
        return build_chat_model(self.config.model)
