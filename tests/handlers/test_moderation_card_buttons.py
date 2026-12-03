"""Кнопки карточек: своя карточка закрывается в учёте, решение уходит остальным карточкам."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from app.bot.handlers.moderation import ban_chat as _ban_chat
from app.bot.handlers.moderation import delete_trigger as _delete_trigger
from app.bot.handlers.moderation import mark_safe as _mark_safe
from app.bot.handlers.moderation import watch_ban_chat as _watch_ban_chat
from app.bot.handlers.moderation import watch_clear_chat as _watch_clear_chat
from app.db.models.chat import ChatWatchStatus
from app.db.models.moderation_card import ModerationCard, ModerationCardKind
from app.db.models.trigger import ModerationStatus
from app.schemas.moderation import ModerationCardUpdate
from app.services import chat_trust_service, chat_watch_service, moderation_card_service
from sqlalchemy import select

from tests.factories import create_chat, create_trigger, create_user
from tests.handlers.conftest import _make_callback

CHANNEL = -1001234567890
PRESSED = 700
OTHER = 701


@pytest.fixture(autouse=True)
def bots(monkeypatch):
    bot = MagicMock()
    bot.send_message = AsyncMock()
    bot.send_rich_message = AsyncMock()
    bot.leave_chat = AsyncMock()
    monkeypatch.setattr(chat_watch_service, "bot", bot)
    monkeypatch.setattr(chat_trust_service, "bot", bot)
    with patch("app.bot.handlers.moderation.bot", bot):
        yield bot


@pytest.fixture
def service_broker():
    """Сервисы, вызванные из кнопок, своих событий не публикуют."""
    broker = MagicMock()
    broker.publish = AsyncMock()
    with patch.object(moderation_card_service, "broker", broker):
        yield broker


@pytest.fixture
async def published():
    """Публикации события; на момент публикации своя карточка уже должна быть закрыта."""
    calls: list[tuple[ModerationCardUpdate, bool]] = []

    async def _publish(card_update: ModerationCardUpdate) -> None:
        async with moderation_card_service._session_factory() as session:
            pressed = await session.scalar(select(ModerationCard).where(ModerationCard.message_id == PRESSED))
        calls.append((card_update, pressed is not None and pressed.is_open))

    with patch("app.bot.handlers.moderation.publish_card_update", AsyncMock(side_effect=_publish)):
        yield calls


@pytest.fixture
async def setup(db_session):
    await create_user(db_session, id=42)
    chat = await create_chat(db_session, watch_status=ChatWatchStatus.WATCHED, watch_reason="r")
    trigger = await create_trigger(db_session, chat.id, moderation_status=ModerationStatus.FLAGGED)
    for message_id, kind, trigger_id in (
        (PRESSED, ModerationCardKind.TRIGGER, trigger.id),
        (OTHER, ModerationCardKind.CHAT_WATCH, None),
    ):
        db_session.add(
            ModerationCard(
                kind=kind,
                chat_id=chat.id,
                trigger_id=trigger_id,
                channel_id=CHANNEL,
                message_id=message_id,
                html="<p>card</p>",
            )
        )
    await db_session.commit()
    return chat.id, trigger.id


def _callback(data: str) -> MagicMock:
    callback = _make_callback(data, chat_id=CHANNEL)
    callback.message.message_id = PRESSED
    return callback


async def _card(session, message_id: int) -> ModerationCard:
    session.expire_all()
    return await session.scalar(select(ModerationCard).where(ModerationCard.message_id == message_id))


async def test_mark_safe_closes_pressed_card_and_notifies_duplicates(db_session, setup, published):
    chat_id, trigger_id = setup

    await _mark_safe(_callback(f"mod_safe:{trigger_id}"), db_session)

    pressed = await _card(db_session, PRESSED)
    assert pressed.is_open is False
    assert "testmod" in pressed.final_status
    assert published == [
        (ModerationCardUpdate(action="approved", trigger_id=trigger_id, chat_id=chat_id, actor="testmod"), False)
    ]


async def test_delete_closes_pressed_card_and_notifies_duplicates(db_session, setup, published, service_broker):
    chat_id, trigger_id = setup

    await _delete_trigger(_callback(f"mod_del:{trigger_id}"), db_session)

    assert (await _card(db_session, PRESSED)).is_open is False
    assert published == [
        (ModerationCardUpdate(action="deleted", trigger_id=trigger_id, chat_id=chat_id, actor="testmod"), False)
    ]
    service_broker.publish.assert_not_awaited()


async def test_ban_from_trigger_card_closes_other_cards_of_chat(db_session, setup, published, service_broker):
    chat_id, trigger_id = setup

    await _ban_chat(_callback(f"mod_ban:{chat_id}:{trigger_id}"), db_session)

    assert (await _card(db_session, PRESSED)).is_open is False
    assert published == [(ModerationCardUpdate(action="chat_banned", chat_id=chat_id, actor="testmod"), False)]
    service_broker.publish.assert_not_awaited()


async def test_ban_from_watch_card(db_session, setup, published):
    chat_id, _ = setup

    await _watch_ban_chat(_callback(f"cw_ban:{chat_id}"), db_session)

    assert (await _card(db_session, PRESSED)).is_open is False
    assert published == [(ModerationCardUpdate(action="chat_banned", chat_id=chat_id, actor="testmod"), False)]


async def test_clear_from_watch_card(db_session, setup, published, service_broker):
    chat_id, _ = setup

    await _watch_clear_chat(_callback(f"cw_clear:{chat_id}"), db_session)

    assert (await _card(db_session, PRESSED)).is_open is False
    assert published == [(ModerationCardUpdate(action="watch_cleared", chat_id=chat_id, actor="testmod"), False)]
    service_broker.publish.assert_not_awaited()


async def test_already_handled_keeps_card_open_and_publishes_nothing(db_session, setup, published):
    chat_id, _ = setup
    await _watch_clear_chat(_callback(f"cw_clear:{chat_id}"), db_session)
    published.clear()
    async with moderation_card_service._session_factory() as session:
        card = await session.scalar(select(ModerationCard).where(ModerationCard.message_id == PRESSED))
        card.is_open = True
        await session.commit()

    await _watch_clear_chat(_callback(f"cw_clear:{chat_id}"), db_session)

    assert (await _card(db_session, PRESSED)).is_open is True
    assert published == []
