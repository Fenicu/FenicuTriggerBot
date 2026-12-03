"""Сервисы, принимающие решения по триггеру или чату, публикуют событие для карточек."""

from unittest.mock import AsyncMock

import pytest
from app.db.models.chat import ChatWatchStatus
from app.db.models.trigger import ModerationStatus
from app.schemas.moderation import ModerationCardUpdate
from app.services import chat_service, chat_trust_service, chat_watch_service, trigger_service

from tests.factories import create_chat, create_trigger, create_user


@pytest.fixture(autouse=True)
def _quiet_bots(monkeypatch):
    monkeypatch.setattr(chat_trust_service, "bot", AsyncMock())


def _published(mock_card_broker) -> list[ModerationCardUpdate]:
    return [call.args[0] for call in mock_card_broker.publish.await_args_list]


@pytest.fixture
async def flagged(db_session):
    chat = await create_chat(db_session)
    trigger = await create_trigger(db_session, chat.id, moderation_status=ModerationStatus.FLAGGED)
    await db_session.commit()
    return chat.id, trigger.id


async def test_approve_publishes_approved(db_session, flagged, mock_card_broker):
    chat_id, trigger_id = flagged
    admin = await create_user(db_session)

    await trigger_service.approve_trigger(db_session, trigger_id, admin.id, actor="boss", via_admin=True)

    assert _published(mock_card_broker) == [
        ModerationCardUpdate(action="approved", trigger_id=trigger_id, chat_id=chat_id, actor="boss", via_admin=True)
    ]


async def test_approve_missing_trigger_publishes_nothing(db_session, mock_card_broker):
    await trigger_service.approve_trigger(db_session, 999999, 1, actor="boss", via_admin=True)

    mock_card_broker.publish.assert_not_awaited()


async def test_requeue_publishes_requeued(db_session, flagged, mock_card_broker):
    chat_id, trigger_id = flagged

    await trigger_service.requeue_trigger(db_session, trigger_id, actor="boss", via_admin=True)

    assert _published(mock_card_broker) == [
        ModerationCardUpdate(action="requeued", trigger_id=trigger_id, chat_id=chat_id, actor="boss", via_admin=True)
    ]


async def test_requeue_without_actor_is_neutral(db_session, flagged, mock_card_broker):
    chat_id, trigger_id = flagged

    await trigger_service.requeue_trigger(db_session, trigger_id)

    assert _published(mock_card_broker) == [
        ModerationCardUpdate(action="requeued", trigger_id=trigger_id, chat_id=chat_id)
    ]


async def test_delete_by_moderator_publishes_deleted(db_session, flagged, mock_card_broker):
    chat_id, trigger_id = flagged

    await trigger_service.delete_trigger_by_id(db_session, trigger_id, actor="boss", via_admin=True)

    assert _published(mock_card_broker) == [
        ModerationCardUpdate(action="deleted", trigger_id=trigger_id, chat_id=chat_id, actor="boss", via_admin=True)
    ]


async def test_delete_in_chat_publishes_neutral_line(db_session, flagged, mock_card_broker):
    chat_id, trigger_id = flagged

    await trigger_service.delete_trigger_by_id(db_session, trigger_id)

    assert _published(mock_card_broker) == [
        ModerationCardUpdate(action="deleted_in_chat", trigger_id=trigger_id, chat_id=chat_id)
    ]


async def test_delete_without_card_notification(db_session, flagged, mock_card_broker):
    _, trigger_id = flagged

    assert await trigger_service.delete_trigger_by_id(db_session, trigger_id, notify_cards=False) is True

    mock_card_broker.publish.assert_not_awaited()


async def test_delete_missing_trigger_publishes_nothing(db_session, mock_card_broker):
    assert await trigger_service.delete_trigger_by_id(db_session, 999999) is False

    mock_card_broker.publish.assert_not_awaited()


async def test_delete_by_key_publishes_neutral_line(db_session, mock_card_broker):
    chat = await create_chat(db_session)
    trigger = await create_trigger(db_session, chat.id, key_phrase="hello")
    await db_session.commit()
    chat_id, trigger_id = chat.id, trigger.id

    assert await trigger_service.delete_trigger_by_key(db_session, chat_id, "hello") is True

    assert _published(mock_card_broker) == [
        ModerationCardUpdate(action="deleted_in_chat", trigger_id=trigger_id, chat_id=chat_id)
    ]


async def test_delete_all_publishes_chat_scoped_neutral_line(db_session, mock_card_broker):
    chat = await create_chat(db_session)
    await create_trigger(db_session, chat.id)
    await create_trigger(db_session, chat.id)
    await db_session.commit()
    chat_id = chat.id

    assert await trigger_service.delete_all_triggers_by_chat(db_session, chat_id) == 2

    assert _published(mock_card_broker) == [ModerationCardUpdate(action="deleted_in_chat", chat_id=chat_id)]


async def test_delete_all_in_empty_chat_publishes_nothing(db_session, mock_card_broker):
    chat = await create_chat(db_session)
    await db_session.commit()

    assert await trigger_service.delete_all_triggers_by_chat(db_session, chat.id) == 0

    mock_card_broker.publish.assert_not_awaited()


async def test_ban_chat_publishes_chat_banned(db_session, mock_card_broker):
    chat = await create_chat(db_session)
    await db_session.commit()
    chat_id = chat.id

    await chat_service.ban_chat(db_session, chat_id, "spam", actor="boss", via_admin=True)

    assert _published(mock_card_broker) == [
        ModerationCardUpdate(action="chat_banned", chat_id=chat_id, actor="boss", via_admin=True)
    ]


async def test_clear_watch_publishes_watch_cleared(db_session, mock_card_broker):
    chat = await create_chat(db_session, watch_status=ChatWatchStatus.WATCHED, watch_reason="r")
    await db_session.commit()
    chat_id = chat.id

    assert await chat_watch_service.clear_watch(db_session, chat_id, actor="boss", via_admin=True) is True

    assert _published(mock_card_broker) == [
        ModerationCardUpdate(action="watch_cleared", chat_id=chat_id, actor="boss", via_admin=True)
    ]


async def test_clear_watch_without_change_publishes_nothing(db_session, mock_card_broker):
    chat = await create_chat(db_session, watch_status=ChatWatchStatus.CLEARED)
    await db_session.commit()

    assert await chat_watch_service.clear_watch(db_session, chat.id, actor="boss") is False

    mock_card_broker.publish.assert_not_awaited()


async def test_clear_watch_without_card_notification(db_session, mock_card_broker):
    chat = await create_chat(db_session, watch_status=ChatWatchStatus.WATCHED, watch_reason="r")
    await db_session.commit()

    assert await chat_watch_service.clear_watch(db_session, chat.id, notify_cards=False) is True

    mock_card_broker.publish.assert_not_awaited()
