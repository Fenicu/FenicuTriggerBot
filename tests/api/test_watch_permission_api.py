"""Право на правку шаблонов наблюдения: выдача BOT_ADMINS и /users/me."""

import pytest
from app.api.v1.endpoints.auth import create_auth_token
from app.core.config import settings
from app.db.models.user import User
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from tests.factories import create_user


def _headers(user_id: int) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_auth_token(user_id)}"}


@pytest.fixture
async def people(db_session: AsyncSession, monkeypatch):
    owner = await create_user(db_session)
    moderator = await create_user(db_session, is_bot_moderator=True)
    target = await create_user(db_session, is_bot_moderator=True)
    await db_session.commit()
    monkeypatch.setattr(settings, "BOT_ADMINS_STR", str(owner.id))
    return {"owner": owner.id, "moderator": moderator.id, "target": target.id}


async def test_bot_admin_grants_and_revokes_permission(api_client: AsyncClient, db_session: AsyncSession, people):
    resp = await api_client.post(
        f"/api/v1/users/{people['target']}/role", json={"can_edit_watch_rules": True}, headers=_headers(people["owner"])
    )
    assert resp.status_code == 200
    assert resp.json()["can_edit_watch_rules"] is True
    user = await db_session.get(User, people["target"])
    await db_session.refresh(user)
    assert user.can_edit_watch_rules is True

    resp = await api_client.post(
        f"/api/v1/users/{people['target']}/role",
        json={"can_edit_watch_rules": False},
        headers=_headers(people["owner"]),
    )
    assert resp.json()["can_edit_watch_rules"] is False


async def test_moderator_cannot_grant_permission(api_client: AsyncClient, people):
    resp = await api_client.post(
        f"/api/v1/users/{people['target']}/role",
        json={"can_edit_watch_rules": True},
        headers=_headers(people["moderator"]),
    )
    assert resp.status_code == 403


async def test_bot_admin_always_has_permission_in_responses(api_client: AsyncClient, people):
    resp = await api_client.get(f"/api/v1/users/{people['owner']}", headers=_headers(people["owner"]))
    assert resp.json()["can_edit_watch_rules"] is True


async def test_me_exposes_roles(api_client: AsyncClient, people):
    owner = (await api_client.get("/api/v1/users/me", headers=_headers(people["owner"]))).json()
    assert owner["id"] == people["owner"]
    assert owner["is_bot_admin"] is True
    assert owner["can_edit_watch_rules"] is True

    moderator = (await api_client.get("/api/v1/users/me", headers=_headers(people["moderator"]))).json()
    assert moderator["is_bot_admin"] is False
    assert moderator["can_edit_watch_rules"] is False
