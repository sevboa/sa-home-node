import pytest

from sa_home_node.openwebui.compact import (
    SUMMARY_ROLE,
    ChatMessage,
    SummarizeHistory,
    estimate_tokens,
    history_tokens,
)
from sa_home_node.openwebui.config import OpenWebUIConfig
from sa_home_node.openwebui.hook import HistoryCompactionHook

WINDOW = 400
MESSAGE_TOKENS = 12


def message(role: str, tokens: int) -> ChatMessage:
    return ChatMessage(role, "ы" * (tokens * 4))


def history(count: int, tokens: int = MESSAGE_TOKENS) -> list[ChatMessage]:
    return [message("user" if i % 2 == 0 else "assistant", tokens) for i in range(count)]


def hook(config: OpenWebUIConfig, summarize: SummarizeHistory | None = None) -> HistoryCompactionHook:
    return HistoryCompactionHook(config, summarize) if summarize else HistoryCompactionHook(config)


def test_estimate_tokens_counts_text_and_empty():
    assert estimate_tokens("") == 0
    assert estimate_tokens("ы" * 9) == 3
    assert history_tokens(history(3, 5)) == 15


@pytest.mark.parametrize(
    ("keep_recent_ratio", "kept_tail_count"),
    [(0.25, 9), (0.1, 4)],
)
def test_compacts_old_part_when_history_exceeds_threshold(keep_recent_ratio, kept_tail_count):
    full = history(20)
    seen_old_parts = []

    def summarize(old_part):
        seen_old_parts.append(list(old_part))
        return "Резюме старой части истории"

    compacted = hook(
        OpenWebUIConfig(
            context_window_tokens=WINDOW, compact_threshold_ratio=0.5, keep_recent_ratio=keep_recent_ratio
        ),
        summarize,
    )(full)

    assert seen_old_parts == [full[:-kept_tail_count]]
    assert len(compacted) == kept_tail_count + 1
    assert compacted[0] == ChatMessage(SUMMARY_ROLE, "Резюме старой части истории")
    assert compacted[-kept_tail_count:] == full[-kept_tail_count:]
    assert history_tokens(compacted) < history_tokens(full)


@pytest.mark.parametrize(("history_size", "compact_threshold_ratio"), [(4, 0.8), (20, 0.95)])
def test_short_history_is_left_as_is(history_size, compact_threshold_ratio):
    full = history(history_size)
    config = OpenWebUIConfig(context_window_tokens=WINDOW, compact_threshold_ratio=compact_threshold_ratio)

    assert hook(config)(full) == full


def test_summary_keeps_facts_and_decisions():
    full = [
        ChatMessage("user", "Решение: порог сжатия ставим 0.8 от окна"),
        ChatMessage("assistant", "История в config.toml, сжатый фрагмент помечаем ролью summary"),
        *history(20),
    ]
    config = OpenWebUIConfig(context_window_tokens=WINDOW, compact_threshold_ratio=0.5)

    summary = hook(config)(full)[0]

    assert summary.role == SUMMARY_ROLE
    assert "Решение: порог сжатия ставим 0.8 от окна" in summary.content
    assert "История в config.toml" in summary.content
    assert "user:" in summary.content and "assistant:" in summary.content


def test_already_compacted_history_is_not_compacted_again():
    full = [message("user", 100), message("assistant", 100), message("user", 20)]
    config = OpenWebUIConfig(
        context_window_tokens=WINDOW, compact_threshold_ratio=0.5, keep_recent_ratio=0.05
    )

    once = hook(config)(full)

    assert once[0].role == SUMMARY_ROLE
    assert hook(config)(once) == once
    assert sum(1 for item in once if item.role == SUMMARY_ROLE) == 1


def test_growth_after_compaction_keeps_old_summary_verbatim():
    config = OpenWebUIConfig(
        context_window_tokens=WINDOW, compact_threshold_ratio=0.5, keep_recent_ratio=0.05
    )
    once = hook(config)([message("user", 100), message("assistant", 100), message("user", 20)])
    grew = once + history(4, 60)

    twice = hook(config)(grew)

    assert twice[0] == once[0]
    assert "- summary" not in twice[1].content
    assert sum(1 for item in twice if item.role == SUMMARY_ROLE) == 2
    assert twice[-1] == grew[-1]


def test_disabled_config_leaves_history_untouched():
    full = history(40)
    config = OpenWebUIConfig(enabled=False, compact_threshold_ratio=0.1)

    assert hook(config)(full) == full
