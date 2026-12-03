"""Воркер не одобряет автоматически триггеры чата под наблюдением."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from app.db.models.chat import Chat, ChatWatchStatus
from app.db.models.moderation_history import ModerationHistory, ModerationStep
from app.db.models.trigger import ModerationStatus, Trigger
from app.schemas.moderation import ModerationLLMResult
from app.services import chat_trust_service
from sqlalchemy import select

from tests.factories import create_chat, create_trigger, create_user

SAFE = ModerationLLMResult(category="Safe", confidence=0.95, reasoning="Обычное приветствие")


@pytest.fixture(autouse=True)
def externals(monkeypatch):
    monkeypatch.setattr(chat_trust_service, "bot", AsyncMock())
    broker = MagicMock()
    broker.publish = AsyncMock()
    valkey = MagicMock()
    valkey.delete = AsyncMock()
    valkey.incr = AsyncMock(return_value=1)
    with (
        patch("app.worker.service.broker", broker),
        patch("app.worker.service.valkey", valkey),
        patch("app.services.trigger_service.valkey", valkey),
    ):
        yield broker


async def _pending(session, **chat_kwargs) -> Trigger:
    chat = await create_chat(session, **chat_kwargs)
    user = await create_user(session)
    trigger = await create_trigger(session, chat.id, user.id, moderation_status=ModerationStatus.PENDING)
    await session.commit()
    return trigger


async def _steps(session, trigger_id: int) -> list[str]:
    rows = await session.execute(select(ModerationHistory.step).where(ModerationHistory.trigger_id == trigger_id))
    return list(rows.scalars().all())


async def test_safe_result_in_watched_chat_is_flagged_and_alerted(db_session, externals):
    from app.worker.service import handle_moderation_result

    trigger = await _pending(
        db_session, watch_status=ChatWatchStatus.WATCHED, watch_reason="подозрительное имя", moderation_safe_streak=5
    )

    await handle_moderation_result(db_session, trigger, SAFE)

    await db_session.refresh(trigger)
    assert trigger.moderation_status == ModerationStatus.FLAGGED
    assert trigger.moderation_reason.startswith("Чат под наблюдением: подозрительное имя")
    assert "Обычное приветствие" in trigger.moderation_reason
    assert trigger.moderation_category == "Watch"

    externals.publish.assert_awaited_once()
    alert = externals.publish.await_args.args[0]
    assert alert.trigger_id == trigger.id
    assert alert.category == "Watch"
    assert "Чат под наблюдением" in alert.reasoning
    assert "Обычное приветствие" in alert.reasoning

    steps = await _steps(db_session, trigger.id)
    assert ModerationStep.AUTO_FLAGGED in steps
    assert ModerationStep.ALERT_SENT in steps
    assert ModerationStep.AUTO_APPROVED not in steps

    chat = await db_session.get(Chat, trigger.chat_id)
    await db_session.refresh(chat)
    assert chat.moderation_safe_streak == 0


async def test_bypass_safe_result_in_watched_chat_is_flagged(db_session, externals):
    from app.worker.service import handle_moderation_result

    trigger = await _pending(db_session, watch_status=ChatWatchStatus.WATCHED, watch_reason="r")
    bypass = ModerationLLMResult(category="Safe", confidence=1.0, reasoning="Нет содержания")

    await handle_moderation_result(db_session, trigger, bypass, llm_used=False)

    await db_session.refresh(trigger)
    assert trigger.moderation_status == ModerationStatus.FLAGGED
    externals.publish.assert_awaited_once()


async def test_safe_result_in_unwatched_chat_stays_safe(db_session, externals):
    from app.worker.service import handle_moderation_result

    trigger = await _pending(db_session, watch_status=ChatWatchStatus.CLEARED, watch_reason="old")

    await handle_moderation_result(db_session, trigger, SAFE)

    await db_session.refresh(trigger)
    assert trigger.moderation_status == ModerationStatus.SAFE
    externals.publish.assert_not_awaited()


async def test_silent_remoderation_in_watched_chat_stays_safe(db_session, externals):
    from app.worker.service import handle_moderation_result

    trigger = await _pending(db_session, watch_status=ChatWatchStatus.WATCHED, watch_reason="r")

    await handle_moderation_result(db_session, trigger, SAFE, silent=True)

    await db_session.refresh(trigger)
    assert trigger.moderation_status == ModerationStatus.SAFE
    externals.publish.assert_not_awaited()


async def test_lost_watch_alert_is_republished(db_session, externals):
    from app.worker.service import handle_moderation_result, republish_missing_alert

    trigger = await _pending(db_session, watch_status=ChatWatchStatus.WATCHED, watch_reason="r")
    await handle_moderation_result(db_session, trigger, SAFE, silent=False)
    # Имитируем потерю: удаляем ALERT_SENT
    rows = await db_session.execute(
        select(ModerationHistory).where(
            ModerationHistory.trigger_id == trigger.id, ModerationHistory.step == ModerationStep.ALERT_SENT
        )
    )
    for row in rows.scalars():
        await db_session.delete(row)
    await db_session.commit()
    externals.publish.reset_mock()

    trigger = await db_session.get(Trigger, trigger.id)
    assert await republish_missing_alert(db_session, trigger) is True
    alert = externals.publish.await_args.args[0]
    assert alert.category == "Watch"
