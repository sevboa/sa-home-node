from collections.abc import Sequence

from sa_home_node.openwebui.compact import (
    ChatMessage,
    SummarizeHistory,
    bullet_summary,
    compact_history,
)
from sa_home_node.openwebui.config import OpenWebUIConfig


class HistoryCompactionHook:
    def __init__(self, config: OpenWebUIConfig, summarize: SummarizeHistory = bullet_summary) -> None:
        self.config = config
        self.summarize = summarize

    def __call__(self, history: Sequence[ChatMessage]) -> list[ChatMessage]:
        if not self.config.enabled:
            return list(history)
        return compact_history(
            history,
            context_window_tokens=self.config.context_window_tokens,
            compact_threshold_ratio=self.config.compact_threshold_ratio,
            keep_recent_ratio=self.config.keep_recent_ratio,
            summarize=self.summarize,
        )
