"""Замок и прогресс backfill: heartbeat, TTL и обнаружение прерванного прогона."""

from unittest.mock import AsyncMock

from app.services import watch_admin_service
from app.services.chat_watch_backfill import Candidate


async def test_start_backfill_uses_short_lock_ttl(monkeypatch):
    valkey = AsyncMock()
    valkey.set.return_value = True
    monkeypatch.setattr(watch_admin_service, "valkey", valkey)
    monkeypatch.setattr(watch_admin_service, "_run_backfill", AsyncMock())

    assert await watch_admin_service.start_backfill("mod") is True

    valkey.set.assert_awaited_once_with(
        watch_admin_service.BACKFILL_LOCK_KEY, "mod", nx=True, ex=watch_admin_service.BACKFILL_LOCK_TTL_SECONDS
    )


async def test_backfill_steps_refresh_lock_and_progress_ttl(monkeypatch):
    valkey = AsyncMock()
    monkeypatch.setattr(watch_admin_service, "valkey", valkey)
    candidates = [Candidate(chat_id=1, title="c", triggers=1, reason="r")]
    monkeypatch.setattr(watch_admin_service, "collect_candidates", AsyncMock(return_value=candidates))

    async def fake_apply(_session, items, *, delay, on_step):
        for _ in items:
            await on_step(True)
        return [c.chat_id for c in items]

    monkeypatch.setattr(watch_admin_service, "apply_candidates", fake_apply)

    await watch_admin_service._run_backfill("mod")

    calls = valkey.expire.await_args_list
    assert any(
        c.args == (watch_admin_service.BACKFILL_LOCK_KEY, watch_admin_service.BACKFILL_LOCK_TTL_SECONDS) for c in calls
    )
    assert any(
        c.args == (watch_admin_service.BACKFILL_PROGRESS_KEY, watch_admin_service.BACKFILL_TTL_SECONDS) for c in calls
    )


async def test_progress_reports_interrupted_when_lock_is_gone(valkey_client, monkeypatch):
    monkeypatch.setattr(watch_admin_service, "valkey", valkey_client)
    await valkey_client.flushdb()
    await valkey_client.hset(
        watch_admin_service.BACKFILL_PROGRESS_KEY,
        mapping={"status": "running", "total": "10", "processed": "3", "watched": "2"},
    )

    progress = await watch_admin_service.get_backfill_progress()

    assert progress["status"] == "interrupted"
    assert progress["processed"] == 3


async def test_progress_reports_running_while_lock_alive(valkey_client, monkeypatch):
    monkeypatch.setattr(watch_admin_service, "valkey", valkey_client)
    await valkey_client.flushdb()
    await valkey_client.hset(
        watch_admin_service.BACKFILL_PROGRESS_KEY, mapping={"status": "running", "total": "10"}
    )
    await valkey_client.set(watch_admin_service.BACKFILL_LOCK_KEY, "mod", ex=60)

    assert (await watch_admin_service.get_backfill_progress())["status"] == "running"
