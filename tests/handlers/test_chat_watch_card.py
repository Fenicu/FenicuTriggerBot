"""Карточка чата под наблюдением в канале модерации и её кнопки."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from app.bot.handlers.moderation import (
    ban_chat as _ban_chat,
)
from app.bot.handlers.moderation import (
    handle_chat_watch_card,
    watch_ban_chat as _watch_ban_chat,
)
from app.bot.handlers.moderation import (
    watch_clear_chat as _watch_clear_chat,
)
from app.schemas.moderation import ChatWatchCardTask
from app.core.config import settings
from app.db.models.chat import BannedChat, Chat, ChatWatchStatus
from app.db.models.moderation_card import ModerationCard
from app.db.models.settings_audit import SettingsAuditLog
from app.db.models.trigger import ModerationStatus
from app.services import chat_trust_service, chat_watch_service
from app.services.rich_html import validate_rich_html
from sqlalchemy import select

from tests.factories import create_banned_chat, create_chat, create_trigger, create_user
from tests.handlers.conftest import _make_callback


def _bot_mock() -> MagicMock:
    m = MagicMock()
    m.send_message = AsyncMock()
    m.send_rich_message = AsyncMock()
    m.leave_chat = AsyncMock()
    return m


@pytest.fixture(autouse=True)
def bots(monkeypatch):
    """Подменить все привязки бота: карточка, доверие, хендлеры модерации."""
    card_bot = _bot_mock()
    handler_bot = _bot_mock()
    publish = AsyncMock()
    monkeypatch.setattr(chat_watch_service, "bot", card_bot)
    monkeypatch.setattr(chat_watch_service, "publish_chat_watch_card", publish)
    monkeypatch.setattr(chat_trust_service, "bot", _bot_mock())
    with patch("app.bot.handlers.moderation.bot", handler_bot):
        yield {"card": card_bot, "handler": handler_bot, "publish": publish}


async def _reload(session, chat: Chat) -> Chat:
    await session.refresh(chat)
    return chat


# ── карточка ─────────────────────────────────────────────────────────────────


async def test_card_shows_chat_reason_trigger_count_and_buttons(db_session, bots):
    chat = await create_chat(
        db_session, title="AtLas <RezerV>", watch_status=ChatWatchStatus.WATCHED, watch_reason="имя «Ищу курьера»"
    )
    await create_trigger(db_session, chat.id)
    await create_trigger(db_session, chat.id)
    await create_trigger(db_session, chat.id, is_deleted=True)
    await db_session.commit()

    await chat_watch_service.send_chat_watch_card(chat.id)

    send = bots["card"].send_rich_message
    send.assert_awaited_once()
    kwargs = send.await_args.kwargs
    assert kwargs["chat_id"] == settings.MODERATION_CHANNEL_ID
    html_text = kwargs["rich_message"].html
    validate_rich_html(html_text)
    assert "AtLas &lt;RezerV&gt;" in html_text
    assert str(chat.id) in html_text
    assert "имя «Ищу курьера»" in html_text
    assert f"<code>{chat.id}</code>" in html_text
    assert "</b> 2</p>" in html_text

    rows = kwargs["reply_markup"].inline_keyboard
    buttons = [b for row in rows for b in row]
    assert buttons[0].url is not None and str(chat.id) in buttons[0].url
    assert buttons[1].callback_data == f"cw_ban:{chat.id}"
    assert buttons[2].callback_data == f"cw_clear:{chat.id}"


async def test_card_send_failure_is_swallowed(db_session, bots):
    chat = await create_chat(db_session, watch_status=ChatWatchStatus.WATCHED, watch_reason="r")
    await db_session.commit()
    bots["card"].send_rich_message.side_effect = RuntimeError("telegram down")

    await chat_watch_service.send_chat_watch_card(chat.id)


async def test_watch_chat_publishes_card_task_once(db_session, bots):
    chat = await create_chat(db_session)
    await db_session.commit()

    await chat_watch_service.watch_chat(db_session, chat.id, "r")
    await chat_watch_service.watch_chat(db_session, chat.id, "r")

    bots["publish"].assert_awaited_once_with(chat.id)
    bots["card"].send_rich_message.assert_not_awaited()


async def test_chat_watch_card_subscriber_sends_and_records(db_session, bots):
    chat = await create_chat(db_session, watch_status=ChatWatchStatus.WATCHED, watch_reason="r")
    await db_session.commit()
    sent = MagicMock(chat_id=-1001234567890, message_id=555)
    bots["card"].send_rich_message.return_value = sent

    await handle_chat_watch_card(ChatWatchCardTask(chat_id=chat.id))

    bots["card"].send_rich_message.assert_awaited_once()
    card = await db_session.scalar(select(ModerationCard).where(ModerationCard.chat_id == chat.id))
    assert card is not None
    assert card.message_id == 555


# ── «Снять наблюдение» ───────────────────────────────────────────────────────


async def test_clear_button_sets_cleared_and_audits(db_session, bots):
    chat = await create_chat(db_session, watch_status=ChatWatchStatus.WATCHED, watch_reason="r")
    await db_session.commit()
    callback = _make_callback(f"cw_clear:{chat.id}", user_id=42)

    await _watch_clear_chat(callback, db_session)

    chat = await _reload(db_session, chat)
    assert chat.watch_status == ChatWatchStatus.CLEARED
    audit = (await db_session.execute(select(SettingsAuditLog))).scalar_one()
    assert audit.user_id == 42
    callback.message.edit_text.assert_awaited_once()
    callback.answer.assert_awaited()


async def test_clear_button_twice_reports_already_handled(db_session, bots):
    chat = await create_chat(db_session, watch_status=ChatWatchStatus.CLEARED)
    await db_session.commit()
    callback = _make_callback(f"cw_clear:{chat.id}")

    await _watch_clear_chat(callback, db_session)

    assert callback.answer.await_args.kwargs.get("show_alert") is True
    callback.message.edit_text.assert_not_awaited()


async def test_clear_button_invalid_data(db_session):
    callback = _make_callback("cw_clear:oops")
    await _watch_clear_chat(callback, db_session)
    callback.answer.assert_awaited_once()


# ── «Забанить чат» ───────────────────────────────────────────────────────────


async def test_ban_button_bans_leaves_and_propagates(db_session, bots):
    offender = await create_user(db_session)
    chat = await create_chat(db_session, title="Shop", watch_status=ChatWatchStatus.WATCHED, watch_reason="r")
    reserve = await create_chat(db_session, title="Reserve")
    await create_trigger(
        db_session, chat.id, offender.id, moderation_status=ModerationStatus.FLAGGED, moderation_reason="Drugs: x"
    )
    await create_trigger(db_session, reserve.id, offender.id)
    await db_session.commit()
    callback = _make_callback(f"cw_ban:{chat.id}")

    await _watch_ban_chat(callback, db_session)

    banned = await db_session.get(BannedChat, chat.id)
    assert banned is not None
    assert "testmod" in banned.reason
    bots["handler"].leave_chat.assert_awaited_once_with(chat.id)
    reserve = await _reload(db_session, reserve)
    assert reserve.watch_status == ChatWatchStatus.WATCHED
    assert "Shop" in reserve.watch_reason
    callback.message.edit_text.assert_awaited_once()


async def test_ban_button_answers_before_watch_propagation(db_session, bots, monkeypatch):
    from app.bot.handlers import moderation

    chat = await create_chat(db_session, watch_status=ChatWatchStatus.WATCHED, watch_reason="r")
    await db_session.commit()
    callback = _make_callback(f"cw_ban:{chat.id}")
    order: list[str] = []
    callback.answer.side_effect = lambda *_a, **_k: order.append("answer")

    async def after(*_args):
        order.append("propagate")

    monkeypatch.setattr(moderation, "_after_chat_banned", after)

    await _watch_ban_chat(callback, db_session)

    assert order == ["answer", "propagate"]


async def test_ban_button_on_banned_chat_reports_already_handled(db_session, bots):
    chat = await create_chat(db_session)
    await create_banned_chat(db_session, chat.id)
    await db_session.commit()
    callback = _make_callback(f"cw_ban:{chat.id}")

    await _watch_ban_chat(callback, db_session)

    assert callback.answer.await_args.kwargs.get("show_alert") is True
    bots["handler"].leave_chat.assert_not_awaited()


async def test_trigger_card_ban_propagates_watch(db_session, bots):
    await create_user(db_session, id=42)
    offender = await create_user(db_session)
    chat = await create_chat(db_session, title="Main shop")
    reserve = await create_chat(db_session)
    trigger = await create_trigger(
        db_session, chat.id, offender.id, moderation_status=ModerationStatus.FLAGGED, moderation_reason="AI Error"
    )
    await create_trigger(db_session, reserve.id, offender.id)
    await db_session.commit()
    callback = _make_callback(f"mod_ban:{chat.id}:{trigger.id}")

    await _ban_chat(callback, db_session)

    reserve = await _reload(db_session, reserve)
    assert reserve.watch_status == ChatWatchStatus.WATCHED
    assert "Main shop" in reserve.watch_reason
