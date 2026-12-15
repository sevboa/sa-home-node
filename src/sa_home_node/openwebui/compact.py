from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass

SUMMARY_ROLE = "summary"
SUMMARY_LINE_PREFIX = "- "
CHARS_PER_TOKEN = 4


@dataclass(frozen=True)
class ChatMessage:
    role: str
    content: str


SummarizeHistory = Callable[[Sequence[ChatMessage]], str]


def estimate_tokens(text: str) -> int:
    if not text:
        return 0
    return math.ceil(len(text) / CHARS_PER_TOKEN)


def history_tokens(history: Sequence[ChatMessage]) -> int:
    return sum(estimate_tokens(message.content) for message in history)


def is_summary(message: ChatMessage) -> bool:
    return message.role == SUMMARY_ROLE


def bullet_summary(old_part: Sequence[ChatMessage]) -> str:
    return "\n".join(f"{SUMMARY_LINE_PREFIX}{message.role}: {message.content}" for message in old_part)


def recent_tail(history: Sequence[ChatMessage], keep_tokens: int) -> list[ChatMessage]:
    tail: list[ChatMessage] = []
    used_tokens = 0
    for message in reversed(history):
        if used_tokens >= keep_tokens:
            break
        tail.append(message)
        used_tokens += estimate_tokens(message.content)
    return list(reversed(tail))


def compact_history(
    history: Sequence[ChatMessage],
    *,
    context_window_tokens: int,
    compact_threshold_ratio: float,
    keep_recent_ratio: float,
    summarize: SummarizeHistory = bullet_summary,
) -> list[ChatMessage]:
    kept_summaries: list[ChatMessage] = []
    pending = list(history)
    while pending and is_summary(pending[0]):
        kept_summaries.append(pending.pop(0))
    if history_tokens(pending) <= context_window_tokens * compact_threshold_ratio:
        return list(history)
    tail = recent_tail(pending, max(1, int(context_window_tokens * keep_recent_ratio)))
    old_part = pending[: len(pending) - len(tail)]
    if not old_part:
        return list(history)
    return [*kept_summaries, ChatMessage(SUMMARY_ROLE, summarize(old_part)), *tail]
