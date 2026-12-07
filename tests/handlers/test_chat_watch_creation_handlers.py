"""Чат под наблюдением: групповая /add и приватный мастер не пропускают модерацию."""

import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from app.db.models.chat import ChatWatchStatus
from app.db.models.trigger import ModerationStatus, Trigger
from app.services import chat_trust_service, chat_watch_service, trigger_service
from sqlalchemy import select

from tests.factories import create_chat, create_user


@pytest.fixture(autouse=True)
def externals(monkeypatch):
    monkeypatch.setattr(chat_trust_service, "bot", AsyncMock())
    monkeypatch.setattr(chat_watch_service, "publish_chat_watch_card", AsyncMock())
    broker = MagicMock()
    broker.publish = AsyncMock()
    valkey = MagicMock()
    for name in ("get", "set", "delete", "incr", "exists"):
        setattr(valkey, name, AsyncMock(return_value=None))
    with (
        patch.object(trigger_service, "broker", broker),
        patch.object(trigger_service, "valkey", valkey),
    ):
        yield


async def _status(session, trigger_id: int) -> ModerationStatus:
    trigger = await session.get(Trigger, trigger_id)
    await session.refresh(trigger)
    return trigger.moderation_status


async def test_group_add_command_in_watched_trusted_chat_goes_to_moderation(db_session):
    from app.bot.handlers.creation import add_trigger

    user = await create_user(db_session, is_trusted=True)
    chat = await create_chat(db_session, is_trusted=True, watch_status=ChatWatchStatus.WATCHED, watch_reason="r")
    await db_session.commit()

    message = MagicMock()
    message.chat.id = chat.id
    message.from_user.id = user.id
    message.answer = AsyncMock()
    message.reply_to_message.model_dump_json.return_value = json.dumps({"text": "content"})
    command = MagicMock(args="watched_key")

    await add_trigger(message, command, db_session, MagicMock(), chat, user)

    trigger = (await db_session.execute(select(Trigger).where(Trigger.chat_id == chat.id))).scalar_one()
    assert trigger.moderation_status == ModerationStatus.PENDING


async def test_private_wizard_in_watched_chat_reports_moderation(db_session):
    from app.bot.handlers.creation_private import _save_via_wizard

    user = await create_user(db_session, is_trusted=True)
    chat = await create_chat(db_session, is_trusted=True, watch_status=ChatWatchStatus.WATCHED, watch_reason="r")
    await db_session.commit()

    bot = MagicMock()
    bot.get_chat_member = AsyncMock(return_value=MagicMock(status="member"))
    with patch("app.bot.handlers.creation_private.valkey") as vk:
        vk.set = AsyncMock(return_value=True)
        vk.eval = AsyncMock()
        result = await _save_via_wizard(
            user_id=user.id,
            chat_id=chat.id,
            content={"text": "x"},
            key_phrase="hi",
            match_type="exact",
            is_case_sensitive=False,
            access_level="all",
            is_template=False,
            session=db_session,
            bot=bot,
        )

    assert result.status == "ok"
    assert result.skip_moderation is False
    assert await _status(db_session, result.trigger_id) == ModerationStatus.PENDING
