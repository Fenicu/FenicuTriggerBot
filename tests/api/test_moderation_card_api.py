"""Решения из админки закрывают карточки модерации с пометкой «в админке»."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from app.api.v1.endpoints.auth import create_auth_token
from app.db.models.chat import ChatWatchStatus
from app.db.models.trigger import ModerationStatus
from app.schemas.moderation import ModerationCardUpdate
from app.services import chat_trust_service, chat_watch_service
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from tests.factories import create_chat, create_trigger, create_user


@pytest.fixture(autouse=True)
def card_broker(monkeypatch):
    monkeypatch.setattr(chat_trust_service, "bot", AsyncMock())
    monkeypatch.setattr(chat_watch_service, "publish_chat_watch_card", AsyncMock())
    broker = MagicMock()
    broker.publish = AsyncMock()
    with patch("app.services.moderation_card_service.broker", broker):
        yield broker


def _published(broker) -> list[ModerationCardUpdate]:
    return [call.args[0] for call in broker.publish.await_args_list]


@pytest.fixture
async def admin(db_session: AsyncSession) -> dict:
    user = await create_user(db_session, is_bot_moderator=True, username="boss")
    await db_session.commit()
    return {"Authorization": f"Bearer {create_auth_token(user.id)}"}


@pytest.fixture
async def flagged(db_session: AsyncSession) -> tuple[int, int]:
    chat = await create_chat(db_session, watch_status=ChatWatchStatus.WATCHED, watch_reason="r")
    trigger = await create_trigger(db_session, chat.id, moderation_status=ModerationStatus.FLAGGED)
    await db_session.commit()
    return chat.id, trigger.id


async def test_approve(api_client: AsyncClient, admin, flagged, card_broker):
    chat_id, trigger_id = flagged

    resp = await api_client.post(f"/api/v1/triggers/{trigger_id}/approve", headers=admin)

    assert resp.status_code == 200
    assert _published(card_broker) == [
        ModerationCardUpdate(action="approved", trigger_id=trigger_id, chat_id=chat_id, actor="boss", via_admin=True)
    ]


async def test_delete(api_client: AsyncClient, admin, flagged, card_broker):
    chat_id, trigger_id = flagged

    resp = await api_client.delete(f"/api/v1/triggers/{trigger_id}", headers=admin)

    assert resp.status_code == 200
    assert _published(card_broker) == [
        ModerationCardUpdate(action="deleted", trigger_id=trigger_id, chat_id=chat_id, actor="boss", via_admin=True)
    ]


async def test_requeue(api_client: AsyncClient, admin, flagged, card_broker):
    chat_id, trigger_id = flagged

    resp = await api_client.post(f"/api/v1/triggers/{trigger_id}/requeue", headers=admin)

    assert resp.status_code == 200
    assert _published(card_broker) == [
        ModerationCardUpdate(action="requeued", trigger_id=trigger_id, chat_id=chat_id, actor="boss", via_admin=True)
    ]


async def test_content_edit_requeues(api_client: AsyncClient, admin, flagged, card_broker):
    chat_id, trigger_id = flagged

    resp = await api_client.patch(
        f"/api/v1/triggers/{trigger_id}", headers=admin, json={"content": {"text": "new text"}}
    )

    assert resp.status_code == 200
    assert _published(card_broker) == [
        ModerationCardUpdate(action="requeued", trigger_id=trigger_id, chat_id=chat_id, actor="boss", via_admin=True)
    ]


async def test_ban(api_client: AsyncClient, admin, flagged, card_broker):
    chat_id, _ = flagged

    resp = await api_client.post(f"/api/v1/chats/{chat_id}/ban", headers=admin, json={"reason": "spam"})

    assert resp.status_code == 200
    assert _published(card_broker) == [
        ModerationCardUpdate(action="chat_banned", chat_id=chat_id, actor="boss", via_admin=True)
    ]


async def test_unwatch(api_client: AsyncClient, admin, flagged, card_broker):
    chat_id, _ = flagged

    resp = await api_client.post(f"/api/v1/chats/{chat_id}/unwatch", headers=admin)

    assert resp.status_code == 200
    assert _published(card_broker) == [
        ModerationCardUpdate(action="watch_cleared", chat_id=chat_id, actor="boss", via_admin=True)
    ]


async def test_admin_without_username_uses_full_name(api_client: AsyncClient, db_session, flagged, card_broker):
    user = await create_user(db_session, is_bot_moderator=True, username=None, first_name="Анна", last_name="К")
    await db_session.commit()
    chat_id, trigger_id = flagged

    await api_client.post(
        f"/api/v1/triggers/{trigger_id}/approve", headers={"Authorization": f"Bearer {create_auth_token(user.id)}"}
    )

    [update] = _published(card_broker)
    assert update.actor == "Анна К"
