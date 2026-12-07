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
    monkeypatch.setattr(chat_watch_service, "publish_chat_watch_card", mock)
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


async def test_chat_response_has_watch_fields(api_client: AsyncClient, db_session: AsyncSession):
    admin_id = await _admin(db_session)
    chat = await create_chat(db_session, watch_status=ChatWatchStatus.WATCHED, watch_reason="имя")
    await db_session.commit()

    resp = await api_client.get(f"/api/v1/chats/{chat.id}", headers=_headers(admin_id))

    body = resp.json()
    assert body["watch_status"] == "watched"
    assert body["watch_reason"] == "имя"
    assert "watched_at" in body


async def test_list_chats_filters_watched(api_client: AsyncClient, db_session: AsyncSession):
    admin_id = await _admin(db_session)
    watched = await create_chat(db_session, watch_status=ChatWatchStatus.WATCHED, watch_reason="r")
    cleared = await create_chat(db_session, watch_status=ChatWatchStatus.CLEARED)
    plain = await create_chat(db_session)
    await db_session.commit()

    resp = await api_client.get("/api/v1/chats/", params={"is_watched": "true"}, headers=_headers(admin_id))
    assert [c["id"] for c in resp.json()["items"]] == [watched.id]

    resp = await api_client.get("/api/v1/chats/", params={"is_watched": "false"}, headers=_headers(admin_id))
    assert {c["id"] for c in resp.json()["items"]} == {cleared.id, plain.id}


async def test_watch_endpoint_watches_with_reason_and_audits(api_client: AsyncClient, db_session: AsyncSession, card):
    admin_id = await _admin(db_session)
    chat = await create_chat(db_session, watch_status=ChatWatchStatus.CLEARED)
    await db_session.commit()

    resp = await api_client.post(
        f"/api/v1/chats/{chat.id}/watch", json={"reason": "резервный чат магазина"}, headers=_headers(admin_id)
    )

    assert resp.status_code == 200
    body = resp.json()
    assert body["watch_status"] == "watched"
    assert body["watch_reason"] == "резервный чат магазина"
    card.assert_awaited_once_with(chat.id)

    audit = await api_client.get(f"/api/v1/chats/{chat.id}/audit-log", headers=_headers(admin_id))
    changes = audit.json()["items"][0]["changes"]
    assert changes[0] == {"field": "watch_status", "old": "cleared", "new": "watched"}


async def test_watch_endpoint_without_reason_uses_default(api_client: AsyncClient, db_session: AsyncSession):
    admin_id = await _admin(db_session)
    chat = await create_chat(db_session)
    await db_session.commit()

    resp = await api_client.post(f"/api/v1/chats/{chat.id}/watch", headers=_headers(admin_id))

    assert resp.status_code == 200
    assert "вручную" in resp.json()["watch_reason"]


async def test_watch_already_watched_chat_keeps_reason(api_client: AsyncClient, db_session: AsyncSession, card):
    admin_id = await _admin(db_session)
    chat = await create_chat(db_session, watch_status=ChatWatchStatus.WATCHED, watch_reason="старая")
    await db_session.commit()

    resp = await api_client.post(f"/api/v1/chats/{chat.id}/watch", json={"reason": "новая"}, headers=_headers(admin_id))

    assert resp.status_code == 200
    assert resp.json()["watch_reason"] == "старая"
    card.assert_not_awaited()


async def test_unwatch_endpoint_sets_cleared(api_client: AsyncClient, db_session: AsyncSession):
    admin_id = await _admin(db_session)
    chat = await create_chat(db_session, watch_status=ChatWatchStatus.WATCHED, watch_reason="r")
    await db_session.commit()

    resp = await api_client.post(f"/api/v1/chats/{chat.id}/unwatch", headers=_headers(admin_id))

    assert resp.status_code == 200
    assert resp.json()["watch_status"] == "cleared"


async def test_unwatch_never_watched_chat_returns_unchanged(api_client: AsyncClient, db_session: AsyncSession):
    admin_id = await _admin(db_session)
    chat = await create_chat(db_session)
    await db_session.commit()

    resp = await api_client.post(f"/api/v1/chats/{chat.id}/unwatch", headers=_headers(admin_id))

    assert resp.status_code == 200
    assert resp.json()["watch_status"] is None
    await db_session.refresh(chat)
    assert chat.watch_status is None


async def test_unwatch_cleared_chat_returns_unchanged(api_client: AsyncClient, db_session: AsyncSession):
    admin_id = await _admin(db_session)
    chat = await create_chat(db_session, watch_status=ChatWatchStatus.CLEARED)
    await db_session.commit()

    resp = await api_client.post(f"/api/v1/chats/{chat.id}/unwatch", headers=_headers(admin_id))

    assert resp.status_code == 200
    assert resp.json()["watch_status"] == "cleared"


async def test_watch_endpoints_404_and_auth(api_client: AsyncClient, db_session: AsyncSession):
    admin_id = await _admin(db_session)
    plain_user = await create_user(db_session)
    chat = await create_chat(db_session)
    await db_session.commit()

    assert (await api_client.post("/api/v1/chats/-1/watch", headers=_headers(admin_id))).status_code == 404
    assert (await api_client.post("/api/v1/chats/-1/unwatch", headers=_headers(admin_id))).status_code == 404
    resp = await api_client.post(f"/api/v1/chats/{chat.id}/watch", headers=_headers(plain_user.id))
    assert resp.status_code == 403


async def test_users_filter_suspicious_name(api_client: AsyncClient, db_session: AsyncSession):
    admin_id = await _admin(db_session)
    courier = await create_user(db_session, first_name="Ищу", last_name="курьера")
    await create_user(db_session, first_name="Иван")
    await db_session.commit()

    resp = await api_client.get("/api/v1/users/", params={"suspicious_name": "true"}, headers=_headers(admin_id))

    assert [u["id"] for u in resp.json()["items"]] == [courier.id]
