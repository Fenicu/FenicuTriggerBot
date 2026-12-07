"""Страница «Наблюдение» в админском API: очередь, поиск, правила, backfill."""

import asyncio
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from app.api.v1.endpoints.auth import create_auth_token
from app.core.config import settings
from app.db.models.chat import Chat, ChatWatchStatus
from app.db.models.settings_audit import SettingsAuditLog
from app.db.models.trigger import ModerationStatus
from app.db.models.watch_pattern import WatchNamePattern
from app.services import chat_trust_service, chat_watch_service, watch_admin_service
from app.services.chat_watch_service import DEFAULT_NAME_PATTERNS
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.factories import create_banned_chat, create_chat, create_trigger, create_user, create_user_chat


def _headers(user_id: int) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_auth_token(user_id)}"}


@pytest.fixture(autouse=True)
def card(monkeypatch):
    monkeypatch.setattr(chat_trust_service, "bot", AsyncMock())
    mock = AsyncMock()
    monkeypatch.setattr(chat_watch_service, "publish_chat_watch_card", mock)
    return mock


@pytest.fixture
async def staff(db_session: AsyncSession):
    moderator = await create_user(db_session, is_bot_moderator=True, username="mod")
    editor = await create_user(db_session, is_bot_moderator=True, username="editor", can_edit_watch_rules=True)
    await db_session.commit()
    return {"moderator": moderator.id, "editor": editor.id}


async def _reload(session: AsyncSession, chat_id: int) -> Chat:
    session.expire_all()
    return await session.get(Chat, chat_id)


# ── очередь ──────────────────────────────────────────────────────────────────


@pytest.fixture
async def queue_world(db_session: AsyncSession, staff):
    now = datetime.now(UTC)
    author = await create_user(db_session)

    pending = await create_chat(
        db_session,
        title="Pending",
        watch_status=ChatWatchStatus.WATCHED,
        watch_reason="r1",
        watched_at=now - timedelta(days=1),
    )
    await create_trigger(db_session, pending.id, author.id, created_at=now - timedelta(days=2))
    await create_trigger(db_session, pending.id, author.id, moderation_status=ModerationStatus.FLAGGED)
    await create_trigger(db_session, pending.id, author.id, moderation_status=ModerationStatus.FLAGGED, is_deleted=True)

    quiet = await create_chat(
        db_session,
        title="Quiet",
        watch_status=ChatWatchStatus.WATCHED,
        watch_reason="r2",
        watched_at=now - timedelta(days=3),
    )
    await create_trigger(db_session, quiet.id, author.id, created_at=now - timedelta(days=4))

    banned = await create_chat(db_session, watch_status=ChatWatchStatus.WATCHED, watch_reason="r3", watched_at=now)
    await create_trigger(db_session, banned.id, author.id, moderation_status=ModerationStatus.FLAGGED)
    await create_banned_chat(db_session, banned.id)

    manual = await create_chat(db_session, title="Manual")
    cleared = await create_chat(db_session, title="Cleared", watch_status=ChatWatchStatus.WATCHED, watch_reason="r4")
    await db_session.commit()

    await chat_watch_service.watch_chat(db_session, manual.id, "вручную", actor_id=staff["moderator"])
    await chat_watch_service.clear_watch(db_session, cleared.id, actor_id=staff["editor"])
    return {"pending": pending.id, "quiet": quiet.id, "manual": manual.id, "cleared": cleared.id}


async def test_summary_counts(api_client: AsyncClient, staff, queue_world):
    resp = await api_client.get("/api/v1/watch/summary", headers=_headers(staff["moderator"]))

    assert resp.status_code == 200
    body = resp.json()
    assert body["pending"] == 1
    assert body["watched"] == 3
    assert body["cleared"] == 1
    assert body["can_edit_rules"] is False

    editor = (await api_client.get("/api/v1/watch/summary", headers=_headers(staff["editor"]))).json()
    assert editor["can_edit_rules"] is True


async def test_queue_pending_has_counts(api_client: AsyncClient, staff, queue_world):
    resp = await api_client.get("/api/v1/watch/queue", headers=_headers(staff["moderator"]))

    body = resp.json()
    assert [i["chat_id"] for i in body["items"]] == [queue_world["pending"]]
    item = body["items"][0]
    assert item["title"] == "Pending"
    assert item["watch_reason"] == "r1"
    assert item["triggers_total"] == 2
    assert item["triggers_new"] == 1
    assert item["triggers_pending"] == 1
    assert item["watched_by"] is None
    assert body["pagination"]["total"] == 1


async def test_queue_watched_sorted_by_pending_then_newest(api_client: AsyncClient, staff, queue_world):
    resp = await api_client.get(
        "/api/v1/watch/queue", params={"filter": "watched"}, headers=_headers(staff["moderator"])
    )

    items = resp.json()["items"]
    assert [i["chat_id"] for i in items] == [queue_world["pending"], queue_world["manual"], queue_world["quiet"]]
    assert items[1]["watched_by"] == "@mod"


async def test_queue_cleared_shows_who_and_when(api_client: AsyncClient, staff, queue_world):
    resp = await api_client.get(
        "/api/v1/watch/queue", params={"filter": "cleared"}, headers=_headers(staff["moderator"])
    )

    items = resp.json()["items"]
    assert [i["chat_id"] for i in items] == [queue_world["cleared"]]
    assert items[0]["cleared_by"] == "@editor"
    assert items[0]["cleared_at"] is not None


async def test_queue_requires_admin(api_client: AsyncClient, db_session: AsyncSession):
    plain = await create_user(db_session)
    await db_session.commit()
    resp = await api_client.get("/api/v1/watch/queue", headers=_headers(plain.id))
    assert resp.status_code == 403


# ── рецидивисты ──────────────────────────────────────────────────────────────


@pytest.fixture
async def offender_world(db_session: AsyncSession):
    offender = await create_user(db_session, first_name="Shop", username="shop_kz")
    bystander = await create_user(db_session)
    shop = await create_chat(db_session, title="Shop main")
    await create_trigger(
        db_session, shop.id, offender.id, moderation_status=ModerationStatus.FLAGGED, moderation_reason="Drugs: x"
    )
    await create_trigger(db_session, shop.id, bystander.id)
    await create_banned_chat(db_session, shop.id)

    plain = await create_chat(db_session, title="Plain")
    await create_trigger(db_session, plain.id, offender.id)
    await create_trigger(db_session, plain.id, offender.id)
    watched = await create_chat(db_session, title="Watched", watch_status=ChatWatchStatus.WATCHED, watch_reason="r")
    await create_trigger(db_session, watched.id, offender.id)
    cleared = await create_chat(db_session, title="Cleared", watch_status=ChatWatchStatus.CLEARED)
    await create_trigger(db_session, cleared.id, offender.id)
    deleted_only = await create_chat(db_session, title="Deleted only")
    await create_trigger(db_session, deleted_only.id, offender.id, is_deleted=True)
    await db_session.commit()
    return {"offender": offender.id, "shop": shop.id, "plain": plain.id, "watched": watched.id, "cleared": cleared.id}


async def test_offenders_list(api_client: AsyncClient, staff, offender_world):
    resp = await api_client.get("/api/v1/watch/offenders", headers=_headers(staff["moderator"]))

    body = resp.json()
    assert body["pagination"]["total"] == 1
    item = body["items"][0]
    assert item["user_id"] == offender_world["offender"]
    assert item["username"] == "shop_kz"
    assert [c["chat_id"] for c in item["banned_chats"]] == [offender_world["shop"]]
    assert item["banned_chats"][0]["title"] == "Shop main"
    chats = {c["chat_id"]: c for c in item["active_chats"]}
    assert set(chats) == {offender_world["plain"], offender_world["watched"], offender_world["cleared"]}
    assert chats[offender_world["plain"]]["triggers"] == 2
    assert chats[offender_world["plain"]]["watch_status"] is None
    assert chats[offender_world["watched"]]["watch_status"] == "watched"
    assert chats[offender_world["cleared"]]["watch_status"] == "cleared"
    assert item["watchable_chats"] == 1


async def test_watch_offender_chats(api_client: AsyncClient, db_session: AsyncSession, staff, offender_world, card):
    resp = await api_client.post(
        f"/api/v1/watch/offenders/{offender_world['offender']}/watch", headers=_headers(staff["moderator"])
    )

    assert resp.status_code == 200
    assert resp.json()["watched"] == [offender_world["plain"]]
    plain = await _reload(db_session, offender_world["plain"])
    assert plain.watch_status == ChatWatchStatus.WATCHED
    assert "Shop main" in plain.watch_reason
    assert "@mod" in plain.watch_reason
    cleared = await _reload(db_session, offender_world["cleared"])
    assert cleared.watch_status == ChatWatchStatus.CLEARED
    card.assert_awaited_once_with(offender_world["plain"])
    audit = await db_session.scalar(select(SettingsAuditLog).where(SettingsAuditLog.chat_id == offender_world["plain"]))
    assert audit.user_id == staff["moderator"]


async def test_watch_chats_of_non_offender_is_404(api_client: AsyncClient, db_session: AsyncSession, staff):
    user = await create_user(db_session)
    await db_session.commit()
    resp = await api_client.post(f"/api/v1/watch/offenders/{user.id}/watch", headers=_headers(staff["moderator"]))
    assert resp.status_code == 404


# ── подозрительные имена ─────────────────────────────────────────────────────


async def test_suspicious_users_with_chats(api_client: AsyncClient, db_session: AsyncSession, staff):
    courier = await create_user(db_session, first_name="Ищу курьера", username="courier")
    await create_user(db_session, id=777000, first_name="Кладмен")
    await create_user(db_session, first_name="Иван")
    lonely = await create_user(db_session, first_name="Кладмен")
    authored = await create_chat(db_session, title="Authored", watch_status=ChatWatchStatus.WATCHED, watch_reason="r")
    await create_trigger(db_session, authored.id, courier.id)
    member = await create_chat(db_session, title="Member")
    await create_banned_chat(db_session, member.id)
    await create_user_chat(db_session, courier.id, member.id)
    await create_user_chat(db_session, courier.id, authored.id)
    await db_session.commit()

    resp = await api_client.get("/api/v1/watch/suspicious-users", headers=_headers(staff["moderator"]))

    body = resp.json()
    assert body["pagination"]["total"] == 2
    by_id = {i["user_id"]: i for i in body["items"]}
    assert set(by_id) == {courier.id, lonely.id}
    item = by_id[courier.id]
    assert item["pattern"] == DEFAULT_NAME_PATTERNS[0]
    chats = {c["chat_id"]: c for c in item["chats"]}
    assert chats[authored.id]["triggers"] == 1
    assert chats[authored.id]["watch_status"] == "watched"
    assert chats[authored.id]["is_banned"] is False
    assert chats[member.id]["triggers"] == 0
    assert chats[member.id]["is_banned"] is True
    assert item["chats"][0]["chat_id"] == authored.id
    assert by_id[lonely.id]["pattern"] == "кладмен"
    assert by_id[lonely.id]["chats"] == []

    summary = (await api_client.get("/api/v1/watch/summary", headers=_headers(staff["moderator"]))).json()
    assert summary["suspicious_users"] == 2


# ── правила ──────────────────────────────────────────────────────────────────


async def test_patterns_list_has_counts_and_permission(api_client: AsyncClient, db_session: AsyncSession, staff):
    await create_user(db_session, first_name="Кладмен")
    await db_session.commit()

    body = (await api_client.get("/api/v1/watch/patterns", headers=_headers(staff["moderator"]))).json()

    assert [p["pattern"] for p in body["items"]] == list(DEFAULT_NAME_PATTERNS)
    assert [p["matched_users"] for p in body["items"]] == [0, 1, 0]
    assert body["can_edit"] is False


async def test_pattern_changes_require_permission(api_client: AsyncClient, db_session: AsyncSession, staff):
    row = await db_session.scalar(select(WatchNamePattern).where(WatchNamePattern.pattern == "кладмен"))
    headers = _headers(staff["moderator"])

    assert (
        await api_client.post("/api/v1/watch/patterns", json={"pattern": "дроп"}, headers=headers)
    ).status_code == 403
    resp = await api_client.patch(f"/api/v1/watch/patterns/{row.id}", json={"is_enabled": False}, headers=headers)
    assert resp.status_code == 403
    assert (await api_client.delete(f"/api/v1/watch/patterns/{row.id}", headers=headers)).status_code == 403


async def test_pattern_crud_by_editor(api_client: AsyncClient, staff):
    headers = _headers(staff["editor"])

    resp = await api_client.post("/api/v1/watch/patterns", json={"pattern": "дроп"}, headers=headers)
    assert resp.status_code == 201
    created = resp.json()
    assert created["is_enabled"] is True
    assert created["created_by"] == staff["editor"]

    resp = await api_client.patch(
        f"/api/v1/watch/patterns/{created['id']}", json={"is_enabled": False, "pattern": "дропы"}, headers=headers
    )
    assert resp.json()["is_enabled"] is False
    assert resp.json()["pattern"] == "дропы"

    assert (await api_client.delete(f"/api/v1/watch/patterns/{created['id']}", headers=headers)).status_code == 204
    assert (await api_client.delete(f"/api/v1/watch/patterns/{created['id']}", headers=headers)).status_code == 404


async def test_invalid_pattern_is_400(api_client: AsyncClient, staff):
    resp = await api_client.post("/api/v1/watch/patterns", json={"pattern": "(ищу"}, headers=_headers(staff["editor"]))
    assert resp.status_code == 400
    assert "регулярное" in resp.json()["detail"]


async def test_bot_admin_can_edit_without_flag(api_client: AsyncClient, db_session: AsyncSession, monkeypatch):
    owner = await create_user(db_session)
    await db_session.commit()
    monkeypatch.setattr(settings, "BOT_ADMINS_STR", str(owner.id))
    resp = await api_client.post("/api/v1/watch/patterns", json={"pattern": "дроп"}, headers=_headers(owner.id))
    assert resp.status_code == 201


async def test_preview_counts_users_samples_and_new_chats(api_client: AsyncClient, db_session: AsyncSession, staff):
    drivers = [await create_user(db_session, first_name=f"Ищу водителя {n}") for n in range(12)]
    await create_user(db_session, id=777000, first_name="Ищу водителя")
    fresh = await create_chat(db_session)
    watched = await create_chat(db_session, watch_status=ChatWatchStatus.WATCHED, watch_reason="r")
    cleared = await create_chat(db_session, watch_status=ChatWatchStatus.CLEARED)
    banned = await create_chat(db_session)
    await create_banned_chat(db_session, banned.id)
    only_deleted = await create_chat(db_session)
    for chat in (fresh, watched, cleared, banned):
        await create_trigger(db_session, chat.id, drivers[0].id)
    await create_trigger(db_session, fresh.id, drivers[1].id)
    await create_trigger(db_session, only_deleted.id, drivers[2].id, is_deleted=True)
    await db_session.commit()

    resp = await api_client.post(
        "/api/v1/watch/patterns/preview", json={"pattern": "ищу\\s*водител"}, headers=_headers(staff["moderator"])
    )

    body = resp.json()
    assert body["matched_users"] == 12
    assert len(body["samples"]) == 10
    assert body["samples"][0]["name"].startswith("Ищу водителя")
    assert body["new_chats"] == 1


async def test_preview_rejects_too_broad_draft(api_client: AsyncClient, db_session: AsyncSession, staff, monkeypatch):
    monkeypatch.setattr(settings, "WATCH_PREVIEW_MAX_USERS", 2)
    for n in range(3):
        await create_user(db_session, first_name=f"Ищу курьера {n}")
    await db_session.commit()

    resp = await api_client.post(
        "/api/v1/watch/patterns/preview", json={"pattern": "ищу"}, headers=_headers(staff["moderator"])
    )

    assert resp.status_code == 400
    assert "слишком широкий" in resp.json()["detail"]


async def test_preview_rejects_too_broad_dry_run(api_client: AsyncClient, db_session: AsyncSession, staff, monkeypatch):
    monkeypatch.setattr(settings, "WATCH_PREVIEW_MAX_USERS", 2)
    for n in range(3):
        await create_user(db_session, first_name=f"Ищу курьера {n}")
    await db_session.commit()

    resp = await api_client.post(
        "/api/v1/watch/backfill/dry-run", json={"pattern": "ищу"}, headers=_headers(staff["moderator"])
    )

    assert resp.status_code == 400
    assert "слишком широкий" in resp.json()["detail"]


async def test_preview_rejects_invalid_pattern(api_client: AsyncClient, staff):
    resp = await api_client.post(
        "/api/v1/watch/patterns/preview", json={"pattern": "a*"}, headers=_headers(staff["moderator"])
    )
    assert resp.status_code == 400


# ── backfill ─────────────────────────────────────────────────────────────────


@pytest.fixture
async def backfill_world(db_session: AsyncSession):
    courier = await create_user(db_session, first_name="Ищу курьера")
    driver = await create_user(db_session, first_name="Ищу водителя")
    by_name = await create_chat(db_session, title="Courier chat")
    await create_trigger(db_session, by_name.id, courier.id)
    by_draft = await create_chat(db_session, title="Driver chat")
    await create_trigger(db_session, by_draft.id, driver.id)
    await db_session.commit()
    return {"by_name": by_name.id, "by_draft": by_draft.id}


async def test_dry_run_caps_item_list_but_reports_total(
    api_client: AsyncClient, db_session: AsyncSession, staff, backfill_world, monkeypatch
):
    monkeypatch.setattr(watch_admin_service, "DRY_RUN_MAX_ITEMS", 1)

    resp = await api_client.post(
        "/api/v1/watch/backfill/dry-run", json={"pattern": "водител"}, headers=_headers(staff["moderator"])
    )

    body = resp.json()
    assert len(body["items"]) == 1
    assert body["total"] == 2


async def test_dry_run_with_draft_pattern(api_client: AsyncClient, db_session: AsyncSession, staff, backfill_world):
    resp = await api_client.post(
        "/api/v1/watch/backfill/dry-run", json={"pattern": "водител"}, headers=_headers(staff["moderator"])
    )

    body = resp.json()
    assert {i["chat_id"] for i in body["items"]} == {backfill_world["by_name"], backfill_world["by_draft"]}
    assert body["total"] == 2
    assert (await _reload(db_session, backfill_world["by_name"])).watch_status is None

    plain = (
        await api_client.post("/api/v1/watch/backfill/dry-run", json={}, headers=_headers(staff["moderator"]))
    ).json()
    assert [i["chat_id"] for i in plain["items"]] == [backfill_world["by_name"]]


@pytest.fixture
async def real_valkey(monkeypatch, valkey_client, db_session):
    monkeypatch.setattr(watch_admin_service, "valkey", valkey_client)
    monkeypatch.setattr(watch_admin_service, "BACKFILL_DELAY_SECONDS", 0)
    monkeypatch.setattr(
        watch_admin_service, "_session_factory", async_sessionmaker(db_session.bind, expire_on_commit=False)
    )
    return valkey_client


async def test_backfill_run_requires_permission(api_client: AsyncClient, staff, real_valkey):
    resp = await api_client.post("/api/v1/watch/backfill/run", headers=_headers(staff["moderator"]))
    assert resp.status_code == 403


async def test_backfill_run_in_background_with_progress(
    api_client: AsyncClient, db_session: AsyncSession, staff, backfill_world, real_valkey, card
):
    idle = (await api_client.get("/api/v1/watch/backfill/progress", headers=_headers(staff["moderator"]))).json()
    assert idle["status"] == "idle"

    resp = await api_client.post("/api/v1/watch/backfill/run", headers=_headers(staff["editor"]))
    assert resp.status_code == 202
    await asyncio.gather(*watch_admin_service.background_tasks)

    progress = (await api_client.get("/api/v1/watch/backfill/progress", headers=_headers(staff["moderator"]))).json()
    assert progress["status"] == "completed"
    assert progress["total"] == 1
    assert progress["processed"] == 1
    assert progress["watched"] == 1
    assert (await _reload(db_session, backfill_world["by_name"])).watch_status == ChatWatchStatus.WATCHED
    card.assert_awaited_once_with(backfill_world["by_name"])


async def test_backfill_run_rejects_second_start(api_client: AsyncClient, staff, real_valkey):
    await real_valkey.set(watch_admin_service.BACKFILL_LOCK_KEY, "1")
    resp = await api_client.post("/api/v1/watch/backfill/run", headers=_headers(staff["editor"]))
    assert resp.status_code == 409
