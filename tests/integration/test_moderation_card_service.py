"""Учёт отправленных карточек модерации (app/services/moderation_card_service.py)."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from app.db.models.moderation_card import ModerationCard, ModerationCardKind
from app.schemas.moderation import ModerationCardUpdate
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


# ── закрытие карточек по решениям ────────────────────────────────────────────

async def _add(session, **overrides) -> ModerationCard:
    values = {
        "kind": ModerationCardKind.TRIGGER,
        "chat_id": -100900,
        "trigger_id": 10,
        "channel_id": -1001234567890,
        "message_id": overrides.pop("message_id"),
        "html": "<p>card</p>",
    }
    values.update(overrides)
    card = ModerationCard(**values)
    session.add(card)
    await session.commit()
    return card


@pytest.fixture
async def cards(db_session):
    return {
        "t10": await _add(db_session, message_id=1),
        "t10_dup": await _add(db_session, message_id=2),
        "t11": await _add(db_session, message_id=3, trigger_id=11),
        "watch": await _add(db_session, message_id=4, kind=ModerationCardKind.CHAT_WATCH, trigger_id=None),
        "other_chat": await _add(db_session, message_id=5, chat_id=-100901, trigger_id=12),
        "closed": await _add(db_session, message_id=6, is_open=False),
    }


async def _claimed_ids(update: ModerationCardUpdate) -> set[int]:
    claimed = await moderation_card_service.claim_open_cards(update, "STATUS")
    return {c.message_id for c in claimed}


async def test_claim_trigger_decision_takes_open_cards_of_trigger(db_session, cards):
    update = ModerationCardUpdate(action="approved", trigger_id=10, chat_id=-100900, actor="mod")

    assert await _claimed_ids(update) == {1, 2}

    by_message = {c.message_id: c for c in await _cards(db_session)}
    assert by_message[1].is_open is False
    assert by_message[1].final_status == "STATUS"
    assert by_message[1].closed_at is not None
    assert by_message[3].is_open is True
    assert by_message[4].is_open is True


async def test_claim_chat_decision_takes_all_open_cards_of_chat(db_session, cards):
    update = ModerationCardUpdate(action="chat_banned", chat_id=-100900, actor="mod")

    assert await _claimed_ids(update) == {1, 2, 3, 4}


async def test_claim_watch_cleared_takes_only_watch_cards_of_chat(db_session, cards):
    update = ModerationCardUpdate(action="watch_cleared", chat_id=-100900, actor="mod")

    assert await _claimed_ids(update) == {4}

    by_message = {c.message_id: c for c in await _cards(db_session)}
    assert [by_message[i].is_open for i in (1, 2, 3)] == [True, True, True]


async def test_claim_bulk_delete_in_chat_takes_only_trigger_cards(db_session, cards):
    update = ModerationCardUpdate(action="deleted_in_chat", chat_id=-100900)

    assert await _claimed_ids(update) == {1, 2, 3}


async def test_claim_twice_returns_nothing_second_time(db_session, cards):
    update = ModerationCardUpdate(action="requeued", trigger_id=11, chat_id=-100900)

    assert await _claimed_ids(update) == {3}
    assert await _claimed_ids(update) == set()


async def test_reopen_card_restores_open_state(db_session, cards):
    [claimed] = await moderation_card_service.claim_open_cards(
        ModerationCardUpdate(action="requeued", trigger_id=11, chat_id=-100900), "STATUS"
    )

    await moderation_card_service.reopen_card(claimed.id)

    [card] = [c for c in await _cards(db_session) if c.message_id == 3]
    assert card.is_open is True
    assert card.closed_at is None
    assert card.final_status is None


async def test_close_card_by_message(db_session, cards):
    await moderation_card_service.close_card(-1001234567890, 1, "pressed")

    by_message = {c.message_id: c for c in await _cards(db_session)}
    assert by_message[1].is_open is False
    assert by_message[1].final_status == "pressed"
    assert by_message[2].is_open is True


async def test_close_card_swallows_errors(db_session):
    with patch.object(moderation_card_service, "_session_factory", MagicMock(side_effect=RuntimeError("db"))):
        await moderation_card_service.close_card(-1001234567890, 1, "pressed")


async def test_publish_card_update_sends_to_durable_queue():
    broker = MagicMock()
    broker.publish = AsyncMock()
    update = ModerationCardUpdate(action="chat_banned", chat_id=-100900, actor="mod", via_admin=True)

    with patch.object(moderation_card_service, "broker", broker):
        await moderation_card_service.publish_card_update(update)

    broker.publish.assert_awaited_once()
    args, kwargs = broker.publish.await_args
    assert args == (update, "q.moderation.card_updates")
    assert kwargs["persist"] is True


async def test_publish_card_update_swallows_errors():
    broker = MagicMock()
    broker.publish = AsyncMock(side_effect=RuntimeError("rabbit down"))

    with patch.object(moderation_card_service, "broker", broker):
        await moderation_card_service.publish_card_update(ModerationCardUpdate(action="chat_banned", chat_id=1))


# ── строка статуса ───────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("update", "expected"),
    [
        (
            ModerationCardUpdate(action="approved", trigger_id=1, actor="mod<1>", via_admin=True),
            "✅ Одобрено <b>mod&lt;1&gt;</b> в админке",
        ),
        (ModerationCardUpdate(action="deleted", trigger_id=1, actor="mod", via_admin=True), "💀 Удалён <b>mod</b> в админке"),
        (ModerationCardUpdate(action="deleted", trigger_id=1, actor="mod"), "💀 Удалён <b>mod</b>"),
        (ModerationCardUpdate(action="deleted_in_chat", trigger_id=1, actor="ignored"), "🗑 Триггер удалён в чате"),
        (
            ModerationCardUpdate(action="requeued", trigger_id=1, actor="mod", via_admin=True),
            "🔄 Отправлен на перепроверку <b>mod</b> в админке",
        ),
        (ModerationCardUpdate(action="requeued", trigger_id=1), "🔄 Отправлен на перепроверку"),
        (ModerationCardUpdate(action="chat_banned", chat_id=1, actor="mod"), "🔨 Чат забанен <b>mod</b>"),
        (ModerationCardUpdate(action="watch_cleared", chat_id=1, actor="mod"), "👁 Наблюдение снято <b>mod</b>"),
        (ModerationCardUpdate(action="approved", trigger_id=1), "✅ Одобрено <b>модератором</b>"),
    ],
)
def test_render_card_status(update, expected):
    assert moderation_card_service.render_card_status(update) == expected


def test_update_requires_target():
    with pytest.raises(ValueError, match="trigger_id or chat_id"):
        ModerationCardUpdate(action="approved")


def test_chat_level_update_requires_chat():
    with pytest.raises(ValueError, match="chat_id"):
        ModerationCardUpdate(action="chat_banned", trigger_id=1)
