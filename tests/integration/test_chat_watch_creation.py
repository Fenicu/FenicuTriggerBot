"""Наблюдение за чатом во всех путях создания триггера."""

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from app.db.models.chat import ChatWatchStatus
from app.db.models.trigger import ModerationStatus, Trigger
from app.services import chat_trust_service, chat_watch_service, trigger_service, watch_rules_service

from tests.factories import create_banned_chat, create_chat, create_trigger, create_user


@pytest.fixture(autouse=True)
def externals(monkeypatch):
    monkeypatch.setattr(chat_trust_service, "bot", AsyncMock())
    card = AsyncMock()
    monkeypatch.setattr(chat_watch_service, "publish_chat_watch_card", card)
    broker = MagicMock()
    broker.publish = AsyncMock()
    valkey = MagicMock()
    for name in ("get", "set", "delete", "incr", "exists"):
        setattr(valkey, name, AsyncMock(return_value=None))
    with (
        patch.object(trigger_service, "broker", broker),
        patch.object(trigger_service, "valkey", valkey),
    ):
        yield {"card": card, "broker": broker}


async def _status(session, trigger_id: int) -> ModerationStatus:
    trigger = await session.get(Trigger, trigger_id)
    await session.refresh(trigger)
    return trigger.moderation_status


async def test_create_trigger_in_watched_chat_never_skips_moderation(db_session, externals):
    user = await create_user(db_session)
    chat = await create_chat(db_session, watch_status=ChatWatchStatus.WATCHED, watch_reason="r")
    await db_session.commit()

    trigger = await trigger_service.create_trigger(
        db_session, chat.id, "key", {"text": "hi"}, created_by=user.id, skip_moderation=True
    )

    assert await _status(db_session, trigger.id) == ModerationStatus.PENDING
    externals["broker"].publish.assert_awaited_once()


async def test_create_trigger_by_suspicious_author_watches_chat_and_moderates(db_session, externals):
    user = await create_user(db_session, first_name="Ищу курьера")
    chat = await create_chat(db_session, is_trusted=True, trust_auto_granted=True)
    await db_session.commit()

    trigger = await trigger_service.create_trigger(
        db_session, chat.id, "key", {"text": "hi"}, created_by=user.id, skip_moderation=True
    )

    assert await _status(db_session, trigger.id) == ModerationStatus.PENDING
    await db_session.refresh(chat)
    assert chat.watch_status == ChatWatchStatus.WATCHED
    assert chat.is_trusted is False
    externals["card"].assert_awaited_once_with(chat.id)


async def test_create_trigger_by_repeat_offender_watches_chat(db_session):
    user = await create_user(db_session)
    banned = await create_chat(db_session)
    await create_trigger(
        db_session, banned.id, user.id, moderation_status=ModerationStatus.FLAGGED, moderation_reason="Drugs: x"
    )
    await create_banned_chat(db_session, banned.id)
    chat = await create_chat(db_session)
    await db_session.commit()

    await trigger_service.create_trigger(db_session, chat.id, "key", {"text": "hi"}, created_by=user.id)

    await db_session.refresh(chat)
    assert chat.watch_status == ChatWatchStatus.WATCHED


async def test_create_trigger_by_anonymous_admin_does_not_watch_chat(db_session, externals):
    """@GroupAnonymousBot общий на все чаты: его отмеченные триггеры в бане ничего не значат."""
    anonymous = await create_user(db_session, id=1087968824, first_name="Group", username="GroupAnonymousBot")
    banned = await create_chat(db_session)
    await create_trigger(
        db_session, banned.id, anonymous.id, moderation_status=ModerationStatus.FLAGGED, moderation_reason="Drugs: x"
    )
    await create_banned_chat(db_session, banned.id)
    chat = await create_chat(db_session)
    await db_session.commit()

    trigger = await trigger_service.create_trigger(
        db_session, chat.id, "key", {"text": "hi"}, created_by=anonymous.id, skip_moderation=True
    )

    assert await _status(db_session, trigger.id) == ModerationStatus.SAFE
    await db_session.refresh(chat)
    assert chat.watch_status is None
    externals["card"].assert_not_awaited()


async def test_backtracking_pattern_does_not_block_trigger_creation(db_session, externals):
    """Катастрофический шаблон проверяется с statement_timeout и не вешает создание."""
    await watch_rules_service.create_pattern(db_session, r"(\w+\s?)+кладмен", created_by=None)
    user = await create_user(db_session, first_name="a" * 26)
    chat = await create_chat(db_session)
    await db_session.commit()

    trigger = await asyncio.wait_for(
        trigger_service.create_trigger(db_session, chat.id, "key", {"text": "hi"}, created_by=user.id),
        timeout=8,
    )

    assert trigger.id is not None
    await db_session.refresh(chat)
    assert chat.watch_status is None


async def test_create_trigger_survives_watch_check_failure(db_session, externals):
    """Сбой проверки автора не откатывает сессию вызывающего и не теряет триггер."""
    user = await create_user(db_session)
    chat = await create_chat(db_session)
    await db_session.commit()

    with patch.object(
        trigger_service, "ensure_watch_for_author_isolated", new=AsyncMock(side_effect=RuntimeError("boom"))
    ):
        trigger = await trigger_service.create_trigger(db_session, chat.id, "key", {"text": "hi"}, created_by=user.id)

    assert trigger.id is not None
    # Объект чата не протух после ошибки: заголовок читается без MissingGreenlet
    assert chat.title == "Test Chat"


async def test_create_trigger_in_cleared_chat_keeps_skip(db_session):
    user = await create_user(db_session, first_name="Ищу курьера")
    chat = await create_chat(db_session, watch_status=ChatWatchStatus.CLEARED)
    await db_session.commit()

    trigger = await trigger_service.create_trigger(
        db_session, chat.id, "key", {"text": "hi"}, created_by=user.id, skip_moderation=True
    )

    assert await _status(db_session, trigger.id) == ModerationStatus.SAFE


async def test_api_skip_moderation_is_off_for_watched_chat(db_session):
    from app.api.v1.endpoints.triggers import _skip_moderation

    admin = await create_user(db_session, is_bot_moderator=True)
    watched = await create_chat(db_session, is_trusted=True, watch_status=ChatWatchStatus.WATCHED)
    plain = await create_chat(db_session)

    assert _skip_moderation(admin, watched) is False
    assert _skip_moderation(admin, plain) is True
