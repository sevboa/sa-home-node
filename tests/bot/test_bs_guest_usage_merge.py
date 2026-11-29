from __future__ import annotations

from sa_home_node.bot.context import no_guest_usage
from sa_home_node.bot.spec import BotSpec

FIRST_TEXT = "первый кусок"
SECOND_TEXT = "второй кусок"
LIVE_TEXT = "живой текст"


async def test_context_default_guest_usage_is_no_guest_usage():
    from sa_home_node.bot.context import BotContext

    assert BotContext.guest_usage is no_guest_usage


async def test_spec_field_holds_function():
    from sa_home_node.bot.run import _merged_guest_usage

    async def usage(chat_id: int) -> str:
        return FIRST_TEXT

    spec = BotSpec(guest_usage=usage)
    assert spec.guest_usage is usage
    assert _merged_guest_usage([spec]) is not None


async def test_merged_without_field_keeps_default():
    from sa_home_node.bot.run import _merged_guest_usage

    merged = _merged_guest_usage([BotSpec(), BotSpec()])
    assert await merged(1) == await no_guest_usage(1)


async def test_merged_joins_nonempty_answers():
    from sa_home_node.bot.run import _merged_guest_usage

    async def first(chat_id: int) -> str:
        return FIRST_TEXT

    async def second(chat_id: int) -> str:
        return SECOND_TEXT

    merged = _merged_guest_usage([BotSpec(guest_usage=first), BotSpec(guest_usage=second)])
    assert await merged(7) == f"{FIRST_TEXT}\n\n{SECOND_TEXT}"


async def test_merged_skips_broken_function():
    from sa_home_node.bot.run import _merged_guest_usage

    async def broken(chat_id: int) -> str:
        raise RuntimeError("сломался")

    async def alive(chat_id: int) -> str:
        return LIVE_TEXT

    merged = _merged_guest_usage([BotSpec(guest_usage=broken), BotSpec(guest_usage=alive)])
    assert await merged(3) == LIVE_TEXT


async def test_merged_logs_broken_function(caplog):
    from sa_home_node.bot.run import _merged_guest_usage

    async def broken(chat_id: int) -> str:
        raise RuntimeError("сломался")

    async def alive(chat_id: int) -> str:
        return LIVE_TEXT

    merged = _merged_guest_usage([BotSpec(guest_usage=broken), BotSpec(guest_usage=alive)])
    await merged(3)
    assert any(record.exc_info is not None for record in caplog.records)


async def test_merged_all_empty_keeps_default():
    from sa_home_node.bot.run import _merged_guest_usage

    async def empty(chat_id: int) -> str:
        return ""

    merged = _merged_guest_usage([BotSpec(guest_usage=empty), BotSpec(guest_usage=empty)])
    assert await merged(4) == await no_guest_usage(4)
