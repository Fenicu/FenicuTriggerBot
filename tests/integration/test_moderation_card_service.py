"""Учёт отправленных карточек модерации (app/services/moderation_card_service.py)."""

from unittest.mock import MagicMock, patch

from app.db.models.moderation_card import ModerationCard, ModerationCardKind
from app.services import moderation_card_service
from sqlalchemy import select


def _message(message_id: int, chat_id: int = -1001234567890) -> MagicMock:
    message = MagicMock()
    message.message_id = message_id
    message.chat.id = chat_id
    return message


async def _cards(session) -> list[ModerationCard]:
    session.expire_all()
    return list((await session.execute(select(ModerationCard).order_by(ModerationCard.id))).scalars())


async def test_record_card_stores_trigger_card(db_session):
    await moderation_card_service.record_card(
        kind=ModerationCardKind.TRIGGER,
        chat_id=-100777,
        trigger_id=55,
        message=_message(901),
        html="<p>card</p>",
        media_file_id="FILE1",
        media_type="photo",
    )

    [card] = await _cards(db_session)
    assert card.kind == ModerationCardKind.TRIGGER
    assert card.chat_id == -100777
    assert card.trigger_id == 55
    assert card.channel_id == -1001234567890
    assert card.message_id == 901
    assert card.html == "<p>card</p>"
    assert card.media_file_id == "FILE1"
    assert card.media_type == "photo"
    assert card.is_open is True
    assert card.closed_at is None
    assert card.final_status is None


async def test_record_card_stores_watch_card_without_trigger(db_session):
    await moderation_card_service.record_card(
        kind=ModerationCardKind.CHAT_WATCH, chat_id=-100778, trigger_id=None, message=_message(902), html="<p>w</p>"
    )

    [card] = await _cards(db_session)
    assert card.kind == ModerationCardKind.CHAT_WATCH
    assert card.trigger_id is None
    assert card.media_file_id is None


async def test_record_card_swallows_db_errors(db_session):
    broken = MagicMock(side_effect=RuntimeError("db down"))
    with patch.object(moderation_card_service, "_session_factory", broken):
        await moderation_card_service.record_card(
            kind=ModerationCardKind.TRIGGER, chat_id=1, trigger_id=1, message=_message(1), html="<p>x</p>"
        )

    assert await _cards(db_session) == []


async def test_record_card_ignores_missing_message(db_session):
    await moderation_card_service.record_card(
        kind=ModerationCardKind.TRIGGER, chat_id=1, trigger_id=1, message=None, html="<p>x</p>"
    )

    assert await _cards(db_session) == []
