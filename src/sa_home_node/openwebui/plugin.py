from sa_home_node.openwebui.compact import SummarizeHistory, bullet_summary
from sa_home_node.openwebui.config import OpenWebUIConfig
from sa_home_node.openwebui.hook import HistoryCompactionHook
from sa_home_node.plugins import Plugin

PLUGIN = Plugin(name="openwebui", config_model=OpenWebUIConfig)


def history_compaction_hook(
    config: OpenWebUIConfig | None = None,
    summarize: SummarizeHistory = bullet_summary,
) -> HistoryCompactionHook:
    return HistoryCompactionHook(OpenWebUIConfig() if config is None else config, summarize)
