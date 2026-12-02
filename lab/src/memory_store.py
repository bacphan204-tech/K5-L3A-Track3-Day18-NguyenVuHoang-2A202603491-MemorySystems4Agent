from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile

from vi_text import normalize_text, split_sentences

PROFILE_FIELDS = {
    "name": "Tên",
    "location": "Nơi ở hiện tại",
    "profession": "Nghề nghiệp hiện tại",
    "response_style": "Kiểu trả lời mong muốn",
    "interests": "Mối quan tâm kỹ thuật",
    "favorite_drink": "Đồ uống yêu thích",
    "favorite_food": "Món ăn yêu thích",
    "pet": "Thú cưng",
}

SELF = r"(?:mình|tôi|em|tớ)"
CLAUSE_END = (
    r"(?=\s*(?:[.!?;,]|$|\s(?:chứ|nhưng|dù|còn|và\s+(?:đang|mình|tôi|làm|nghề))\b))"
)
FACT_PATTERNS = {
    "name": (rf"\b(?:{SELF}\s+tên(?:\s+là)?|tên\s+{SELF}\s+là)\s+(.+?){CLAUSE_END}",),
    "location": (
        rf"\b(?:nơi\s+ở\s+(?:hiện\s+tại\s+)?(?:của\s+{SELF}\s+)?(?:là|đã\s+cập\s+nhật\s+từ.+?\s+sang)|(?:{SELF}\s+(?:(?:hiện(?:\s+tại)?|vẫn|đang)\s+)*|(?:hiện|giờ)\s+)(?:chuyển\s+sang\s+)?(?:sống\s+)?ở)\s+(.+?){CLAUSE_END}",
        rf"\b{SELF}\s+đang\s+làm\s+việc\s+ở\s+(.+?)\s+(?:vài|mấy|\d+)\s+tháng\b",
    ),
    "profession": (
        rf"\b(?:nghề(?:\s+nghiệp)?\s+(?:(?:hiện\s+tại|của\s+{SELF}|thì|vẫn)\s+)*là|{SELF}\s+(?:(?:hiện|vẫn|đang)\s+)*làm|giờ\s+chuyển\s+sang)\s+(.+?){CLAUSE_END}",
    ),
    "favorite_drink": (rf"\b(?:đồ uống yêu thích(?: của {SELF})? là|{SELF} thích uống)\s+(.+?){CLAUSE_END}",),
    "favorite_food": (rf"\b(?:món ăn yêu thích(?: của {SELF})? là|{SELF} thích ăn)\s+(.+?){CLAUSE_END}",),
    "pet": (rf"\b{SELF}\s+(?:đang\s+)?nuôi\s+(.+?){CLAUSE_END}",),
    "interests": (
        rf"\b{SELF}\s+(?:đang\s+|vẫn\s+)?(?:quan tâm(?:\s+nhiều)?\s+đến|thích(?!\s+(?:uống|ăn|cách|kiểu|câu|tin|so sánh)))\s+(.+?)(?=[.!?;]|$)",
    ),
}
QUESTION_CUE = re.compile(
    r"\b(?:là gì|tên gì|ở đâu|nghề gì|con gì|thế nào|phải không|đúng không)\b"
    r"|^(?:bạn có (?:biết|thể)|nhắc lại giúp|đâu (?:là|mới))", re.I
)
TENTATIVE = re.compile(r"\b(?:có lẽ|hình như|chắc là|có thể)\b", re.I)
NEGATED = re.compile(r"\b(?:không(?:\s+còn|\s+phải)?|chưa)\s*$", re.I)
NOISE = re.compile(
    r"\b(?:chỉ là nơi|chỉ là câu đùa|đi họp|ra họp|để họp|đi công tác|du lịch|nghỉ mát|ví dụ cũ)\b",
    re.I,
)
SUMMARY_FACT = re.compile(r"^\[([a-z_]+)\] (.+)$")


def estimate_tokens(text: str) -> int:
    return (len(text.strip()) + 3) // 4


@dataclass
class UserProfileStore:
    root_dir: Path

    def path_for(self, user_id: str) -> Path:
        if not user_id or any(char in user_id for char in "/\\:") or user_id in {".", ".."}:
            raise ValueError("User ID is empty or contains a path separator.")
        # Preserve readable lowercase IDs and encode the rest without case-fold collisions on Windows.
        if re.fullmatch(r"[a-z0-9_-]{1,72}", user_id) and not re.fullmatch(
            r"con|prn|aux|nul|com[0-9]|lpt[0-9]", user_id
        ):
            directory = user_id
        else:
            directory = "~" + sha256(user_id.encode("utf-8")).hexdigest()
        path = self.root_dir / directory / "User.md"
        if path.resolve() != self.root_dir.resolve() / directory / "User.md":
            raise ValueError("Profile path is redirected.")
        return path

    def read_text(self, user_id: str) -> str:
        try:
            return self.path_for(user_id).read_text(encoding="utf-8")
        except FileNotFoundError:
            return ""

    def write_text(self, user_id: str, content: str) -> Path:
        path = self.path_for(user_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary_path = None
        try:
            with NamedTemporaryFile("w", encoding="utf-8", newline="\n", dir=path.parent, delete=False) as temp:
                temporary_path = Path(temp.name)
                temp.write(content)
            os.replace(temporary_path, path)
        finally:
            if temporary_path is not None:
                temporary_path.unlink(missing_ok=True)
        return path

    def edit_text(self, user_id: str, search_text: str, replacement: str) -> bool:
        profile = self.read_text(user_id)
        if not search_text or search_text not in profile:
            return False
        self.write_text(user_id, profile.replace(search_text, replacement, 1))
        return True

    def file_size(self, user_id: str) -> int:
        try:
            return self.path_for(user_id).stat().st_size
        except FileNotFoundError:
            return 0


def is_question(sentence: str) -> bool:
    return sentence.endswith("?") or bool(QUESTION_CUE.search(sentence))


def profile_candidates(message: str) -> dict[str, tuple[str, float]]:
    candidates = {}
    for sentence in split_sentences(message):
        if is_question(sentence):
            continue
        for field_name, patterns in FACT_PATTERNS.items():
            for pattern in patterns:
                for match in re.finditer(pattern, sentence, re.I):
                    before = sentence[max(0, match.start() - 30):match.start()]
                    value = match[1].strip(" \"“”")
                    value = re.split(
                        r"\s+(?:cho (?:một|startup|công ty)|trong giai đoạn|mỗi ngày|từ tuần này)\b",
                        value, maxsplit=1, flags=re.I,
                    )[0]
                    if field_name in {"name", "location", "profession"} and (
                        NEGATED.search(before)
                        or NOISE.search(value)
                        or re.match(r"(?i)(?:việc|không|như|đó|đâu)\b", value)
                    ):
                        continue
                    confidence = 0.45 if TENTATIVE.search(before + " " + match[0]) else 0.95
                    if value and len(value) <= 140 and "<!--" not in value:
                        previous = candidates.get(field_name)
                        if previous is None or confidence >= previous[1]:
                            candidates[field_name] = (value, confidence)

        style = re.search(r"\b(?:trả lời|câu trả lời|kiểu (?:trình bày|giải thích)|style)\b", sentence, re.I)
        if style and re.search(r"\b(?:muốn|hãy|thích|ưu tiên|vẫn giữ)\b", sentence, re.I):
            style_text = sentence[style.start():]
            preferences = []
            bullets = re.search(r"\b\d+\s+bullet\b", style_text, re.I)
            if re.search(r"\b(?:ngắn(?: gọn)?|gọn|súc tích)\b", style_text, re.I):
                preferences.append("ngắn gọn")
            if bullets:
                preferences.append(bullets[0])
            elif re.search(r"\bbullet\b", style_text, re.I):
                preferences.append("có bullet")
            example = re.search(r"\bví dụ(?:\s+(?:thực tế|thực chiến|cụ thể))?\b", style_text, re.I)
            if example:
                preferences.append("có " + example[0])
            if re.search(r"\btrade-off\b", style_text, re.I):
                preferences.append("ưu tiên so sánh trade-off")
            if preferences:
                value = ", ".join(preferences)
                previous = candidates.get("response_style")
                if previous is None or len(value) >= len(previous[0]):
                    candidates["response_style"] = (value, 0.9)
    return candidates


def extract_profile_updates(message: str) -> dict[str, str]:
    return {key: value for key, (value, confidence) in profile_candidates(message).items() if confidence >= 0.7}


def summary_facts(summary: str) -> dict[str, str]:
    return {match[1]: match[2] for line in summary.splitlines() if (match := SUMMARY_FACT.match(line))}


def facts_from_messages(messages: list[dict[str, str]]) -> dict[str, str]:
    facts = {}
    for message in messages:
        if message["role"] == "user":
            facts.update(extract_profile_updates(message["content"]))
    return facts


def summarize_messages(messages: list[dict[str, str]], max_items: int = 6) -> str:
    facts = {}
    excerpts = []
    for message in messages:
        role, content = message["role"], message["content"]
        if role == "summary":
            facts.update(summary_facts(content))
            excerpts.extend(line[2:] for line in content.splitlines() if line.startswith("- "))
        elif role == "user":
            facts.update(extract_profile_updates(content))
            sentences = split_sentences(content)
            if sentences and not is_question(sentences[0]):
                excerpt = sentences[0]
                if len(excerpt) > 88:
                    excerpt = excerpt[:85].rsplit(" ", 1)[0] + "…"
                excerpts.append(excerpt)
    lines = [f"[{key}] {value}" for key, value in facts.items()]
    unique = list(dict.fromkeys(excerpts))
    if max_items > 0:
        lines.extend(f"- {excerpt}" for excerpt in unique[-max_items:])
    return "\n".join(lines) or ("Đã lược bớt hội thoại cũ." if messages else "")


@dataclass
class CompactMemoryManager:
    threshold_tokens: int
    keep_messages: int
    state: dict[str, dict[str, object]] = field(default_factory=dict)

    def append(self, thread_id: str, role: str, content: str) -> None:
        self._append(thread_id, role, content, max(0, self.keep_messages))

    def append_for_prompt(self, thread_id: str, content: str) -> None:
        self._append(thread_id, "user", content, max(1, self.keep_messages))

    def _append(self, thread_id: str, role: str, content: str, recent_count: int) -> None:
        context = self.state.setdefault(thread_id, {"messages": [], "summary": "", "compactions": 0})
        messages = context["messages"]
        messages.append({"role": role, "content": content})
        old_count = len(messages) - recent_count
        load = estimate_tokens(context["summary"]) + sum(estimate_tokens(item["content"]) for item in messages)
        if old_count > 0 and load > self.threshold_tokens:
            older = [{"role": "summary", "content": context["summary"]}, *messages[:old_count]]
            context["summary"] = summarize_messages(older)
            context["messages"] = messages[old_count:]
            context["compactions"] += 1

    def context(self, thread_id: str) -> dict[str, object]:
        context = self.state.get(thread_id, {"messages": [], "summary": "", "compactions": 0})
        return {**context, "messages": [message.copy() for message in context["messages"]]}

    def compaction_count(self, thread_id: str) -> int:
        return self.context(thread_id)["compactions"]
