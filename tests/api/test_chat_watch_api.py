"""Наблюдение за чатами в админском API."""

from unittest.mock import AsyncMock

import pytest
from app.api.v1.endpoints.auth import create_auth_token
from app.db.models.chat import Chat, ChatWatchStatus
from app.db.models.trigger import ModerationStatus
from app.services import chat_trust_service, chat_watch_service
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from tests.factories import create_chat, create_trigger, create_user


def _headers(user_id: int) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_auth_token(user_id)}"}


@pytest.fixture(autouse=True)
def card(monkeypatch):
    monkeypatch.setattr(chat_trust_service, "bot", AsyncMock())
    mock = AsyncMock()
    monkeypatch.setattr(chat_watch_service, "send_chat_watch_card", mock)
    return mock


async def _admin(session: AsyncSession) -> int:
    user = await create_user(session, is_bot_moderator=True)
    await session.commit()
    return user.id


async def test_api_ban_propagates_watch_to_offender_chats(api_client: AsyncClient, db_session: AsyncSession, card):
    admin_id = await _admin(db_session)
    offender = await create_user(db_session)
    chat = await create_chat(db_session, title="Shop")
    reserve = await create_chat(db_session)
    await create_trigger(
        db_session, chat.id, offender.id, moderation_status=ModerationStatus.FLAGGED, moderation_reason="Drugs: x"
    )
    await create_trigger(db_session, reserve.id, offender.id)
    await db_session.commit()

    resp = await api_client.post(f"/api/v1/chats/{chat.id}/ban", json={"reason": "Нарк"}, headers=_headers(admin_id))

    assert resp.status_code == 200
    reserve = await db_session.get(Chat, reserve.id)
    await db_session.refresh(reserve)
    assert reserve.watch_status == ChatWatchStatus.WATCHED
    card.assert_awaited_once_with(reserve.id)
