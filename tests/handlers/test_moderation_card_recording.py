"""Каждая отправленная карточка модерации записывается в moderation_cards."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from aiogram.exceptions import TelegramRetryAfter
from app.bot.handlers.moderation import handle_moderation_alert as _handle_moderation_alert
from app.core.config import settings
from app.db.models.chat import ChatWatchStatus
from app.db.models.moderation_card import ModerationCard, ModerationCardKind
from app.db.models.trigger import ModerationStatus
from app.schemas.moderation import ModerationAlert
from app.services import chat_watch_service, moderation_card_service
from sqlalchemy import select

from tests.factories import create_chat, create_trigger


def _sent(message_id: int) -> MagicMock:
    message = MagicMock()
    message.message_id = message_id
    message.chat.id = settings.MODERATION_CHANNEL_ID
    return message


def _bot(send_rich: AsyncMock) -> MagicMock:
    bot = MagicMock()
    bot.send_rich_message = send_rich
    bot.send_photo = AsyncMock()
    bot.send_document = AsyncMock()
    return bot


async def _alert(db_session, trigger, bot: MagicMock) -> None:
    alert = ModerationAlert(trigger_id=trigger.id, chat_id=trigger.chat_id, category="Scam", confidence=0.9)
    with (
        patch("app.bot.handlers.moderation.async_session") as maker,
        patch("app.bot.handlers.moderation.bot", bot),
    ):
        ctx = MagicMock()
        ctx.__aenter__ = AsyncMock(return_value=db_session)
        ctx.__aexit__ = AsyncMock(return_value=False)
        maker.return_value = ctx
        await _handle_moderation_alert(alert)


async def _cards(session) -> list[ModerationCard]:
    session.expire_all()
    return list((await session.execute(select(ModerationCard).order_by(ModerationCard.id))).scalars())


@pytest.fixture
async def flagged(db_session):
    chat = await create_chat(db_session)
    trigger = await create_trigger(
        db_session,
        chat.id,
        content={"photo": [{"file_id": "PHOTO1", "file_unique_id": "u", "width": 1, "height": 1}], "caption": "c"},
        moderation_status=ModerationStatus.FLAGGED,
    )
    await db_session.commit()
    return trigger


async def test_alert_card_recorded_with_html_and_media(db_session, flagged):
    bot = _bot(AsyncMock(return_value=_sent(501)))
    trigger_id, chat_id = flagged.id, flagged.chat_id

    await _alert(db_session, flagged, bot)

    [card] = await _cards(db_session)
    sent_html = bot.send_rich_message.await_args.kwargs["rich_message"].html
    assert card.kind == ModerationCardKind.TRIGGER
    assert card.trigger_id == trigger_id
    assert card.chat_id == chat_id
    assert card.channel_id == settings.MODERATION_CHANNEL_ID
    assert card.message_id == 501
    # HTML хранится без медиа-фрагмента: медиа восстанавливается при правке
    assert "tg://" not in card.html
    assert sent_html.endswith(card.html)
    assert card.media_file_id == "PHOTO1"
    assert card.media_type == "photo"
    assert card.is_open is True


async def test_alert_card_recorded_after_retry_after(db_session, flagged):
    retry = TelegramRetryAfter(method=MagicMock(), message="flood", retry_after=0)
    bot = _bot(AsyncMock(side_effect=[retry, _sent(502)]))

    with patch("app.bot.handlers.moderation.asyncio.sleep", AsyncMock()):
        await _alert(db_session, flagged, bot)

    [card] = await _cards(db_session)
    assert card.message_id == 502


async def test_alert_card_recorded_without_media_on_fallback(db_session, flagged):
    bot = _bot(AsyncMock(side_effect=[Exception("rich boom"), _sent(503)]))

    await _alert(db_session, flagged, bot)

    [card] = await _cards(db_session)
    assert card.message_id == 503
    assert card.media_file_id is None
    assert card.media_type is None


async def test_alert_not_recorded_when_send_fails(db_session, flagged):
    bot = _bot(AsyncMock(side_effect=Exception("down")))

    await _alert(db_session, flagged, bot)

    assert await _cards(db_session) == []


async def test_alert_sent_even_if_recording_fails(db_session, flagged):
    bot = _bot(AsyncMock(return_value=_sent(504)))

    with patch.object(moderation_card_service, "_session_factory", MagicMock(side_effect=RuntimeError("db"))):
        await _alert(db_session, flagged, bot)

    bot.send_rich_message.assert_awaited_once()
    assert await _cards(db_session) == []


async def test_watch_card_recorded(db_session, monkeypatch):
    chat = await create_chat(db_session, watch_status=ChatWatchStatus.WATCHED, watch_reason="r")
    await db_session.commit()
    chat_id = chat.id
    bot = _bot(AsyncMock(return_value=_sent(601)))
    monkeypatch.setattr(chat_watch_service, "bot", bot)

    await chat_watch_service.send_chat_watch_card(chat_id)

    [card] = await _cards(db_session)
    assert card.kind == ModerationCardKind.CHAT_WATCH
    assert card.chat_id == chat_id
    assert card.trigger_id is None
    assert card.message_id == 601
    assert card.html == bot.send_rich_message.await_args.kwargs["rich_message"].html
