from __future__ import annotations

from datetime import datetime

import pytest
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, Chat, InputRichMessage, LinkPreviewOptions, Message, User
from botfix import load
from fakebot import FakeBot, make_error

from sa_home_node.bot import ui

T = load("ui/primitives.json")


def callback(bot: FakeBot, *, with_message: bool = True) -> CallbackQuery:
    message = Message(message_id=5, date=datetime(2026, 1, 1), chat=Chat(id=1, type="private")).as_(bot)
    return CallbackQuery(
        id="c",
        from_user=User(id=1, is_bot=False, first_name="u"),
        chat_instance="x",
        message=message if with_message else None,
    )


async def test_redraw_without_options_edits_as_before():
    bot = FakeBot()
    markup = ui.single_button("a", "b")
    await ui.redraw(callback(bot), "новый", markup)
    assert bot.calls == [
        ("edit_message_text", {"text": "новый", "chat_id": 1, "message_id": 5, "reply_markup": markup})
    ]


async def test_redraw_rich_without_options_edits_as_before():
    bot = FakeBot()
    rich = InputRichMessage(html="<b>x</b>")
    await ui.redraw_rich(callback(bot), rich, None)
    call = bot.of("edit_message_text")[0]
    assert call["rich_message"] == rich and "text" not in call


async def test_redraw_passes_options_to_edit_text():
    bot = FakeBot()
    options = LinkPreviewOptions(is_disabled=True)
    await ui.redraw(callback(bot), "новый", None, link_preview_options=options)
    call = bot.of("edit_message_text")[0]
    assert call["link_preview_options"] == options


async def test_redraw_rich_passes_options_to_edit_text():
    bot = FakeBot()
    rich = InputRichMessage(html="<b>x</b>")
    options = LinkPreviewOptions(is_disabled=True)
    await ui.redraw_rich(callback(bot), rich, None, link_preview_options=options)
    call = bot.of("edit_message_text")[0]
    assert call["link_preview_options"] == options


async def test_redraw_ignores_bad_request_with_options():
    bot = FakeBot()
    bot.script["edit_message_text"] = [make_error("bad", "message is not modified")]
    await ui.redraw(callback(bot), "новый", None, link_preview_options=LinkPreviewOptions(is_disabled=True))
    assert len(bot.of("edit_message_text")) == 1


async def test_redraw_rich_ignores_bad_request_with_options():
    bot = FakeBot()
    rich = InputRichMessage(html="<b>x</b>")
    bot.script["edit_message_text"] = [TelegramBadRequest(method=None, message="same")]
    await ui.redraw_rich(callback(bot), rich, None, link_preview_options=LinkPreviewOptions(is_disabled=True))
    assert len(bot.of("edit_message_text")) == 1


async def test_redraw_ignores_missing_message_with_options():
    bot = FakeBot()
    await ui.redraw(
        callback(bot, with_message=False),
        "новый",
        None,
        link_preview_options=LinkPreviewOptions(is_disabled=True),
    )
    assert bot.of("edit_message_text") == []
    await ui.redraw_rich(
        callback(bot, with_message=False),
        InputRichMessage(html="x"),
        None,
        link_preview_options=LinkPreviewOptions(is_disabled=True),
    )
    assert bot.of("edit_message_text") == []


async def test_redraw_propagates_other_error_with_options():
    bot = FakeBot()
    bot.script["edit_message_text"] = [make_error("net")]
    with pytest.raises(Exception, match="net"):
        await ui.redraw(
            callback(bot), "новый", None, link_preview_options=LinkPreviewOptions(is_disabled=True)
        )
