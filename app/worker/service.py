import logging
import tempfile
from dataclasses import dataclass
from pathlib import Path

from app.core.broker import broker
from app.core.valkey import valkey
from app.db.models.chat import BannedChat, Chat
from app.db.models.moderation_history import ModerationHistory, ModerationStep
from app.db.models.trigger import ModerationStatus, Trigger
from app.schemas.moderation import ModerationAlert, ModerationLLMResult, TriggerModerationTask
from app.services.chat_trust_service import register_moderation_outcome
from app.services.chat_watch_service import WATCH_CATEGORY, get_watch_reason
from app.services.moderation_history_service import add_history_step
from app.services.trigger_service import invalidate_triggers_cache
from app.worker.image import (
    combine_frames_horizontal,
    extract_frames_from_video_path,
    resize_image,
)
from app.worker.telegram import download_file, download_file_to_path, get_telegram_file_url
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

VIDEO_TYPES = {"video", "video_note", "animation"}
# Речь не распознаётся: без подписи, текста и ссылок такое медиа не модерируется
SPEECH_TYPES = {"voice", "audio"}


@dataclass
class MediaResult:
    """Результат обработки медиа: картинка для vision-модели."""

    image: bytes | None = None


async def moderation_skip_reason(session: AsyncSession, trigger_id: int) -> str | None:
    """Причина пропустить модерацию или None.

    Чат забанен/неактивен или триггер удалён/отсутствует — модерировать незачем
    (не тратим inference, не шлём alert).
    """
    trigger = await session.get(Trigger, trigger_id, populate_existing=True)
    if trigger is None or trigger.is_deleted:
        return "deleted"
    if await session.get(BannedChat, trigger.chat_id, populate_existing=True) is not None:
        return "banned"
    chat = await session.get(Chat, trigger.chat_id, populate_existing=True)
    if chat is not None and not chat.is_active:
        return "inactive"
    if trigger.moderation_status != ModerationStatus.PENDING:
        return "already_moderated"
    return None


async def republish_missing_alert(session: AsyncSession, trigger: Trigger) -> bool:
    """Повторно опубликовать алерт, если он потерялся между коммитом вердикта и отправкой.

    Повторная доставка задачи после падения воркера видит already_moderated и
    подтверждает сообщение. Без этого модераторы не узнали бы о FLAGGED-триггере.
    Дубликат в редком случае падения уже после publish допустим — потеря хуже.
    """
    if trigger.moderation_status != ModerationStatus.FLAGGED:
        return False

    stmt = (
        select(ModerationHistory.step, ModerationHistory.details)
        .where(ModerationHistory.trigger_id == trigger.id)
        .order_by(ModerationHistory.created_at.desc(), ModerationHistory.id.desc())
    )
    verdict_step: str | None = None
    verdict_details: dict = {}
    for step, details in (await session.execute(stmt)).all():
        if step == ModerationStep.ALERT_SENT:
            return False
        if step in (ModerationStep.AUTO_FLAGGED, ModerationStep.AUTO_ERROR):
            verdict_step = step
            verdict_details = details or {}
            break

    if verdict_step == ModerationStep.AUTO_ERROR:
        alert = ModerationAlert(
            trigger_id=trigger.id,
            chat_id=trigger.chat_id,
            category="Error",
            reasoning="AI failed to process",
        )
    elif verdict_step == ModerationStep.AUTO_FLAGGED:
        category = verdict_details.get("category") or trigger.moderation_category
        if not category:
            logger.warning("Trigger %d: no category for lost alert, skipping", trigger.id)
            return False
        alert = ModerationAlert(
            trigger_id=trigger.id,
            chat_id=trigger.chat_id,
            category=category,
            confidence=verdict_details.get("confidence", trigger.moderation_confidence),
            reasoning=verdict_details.get("reasoning") or trigger.moderation_reason,
        )
    else:
        return False

    await broker.publish(alert, "q.moderation.alerts", persist=True)
    await add_history_step(session, trigger.id, ModerationStep.ALERT_SENT)
    await session.commit()
    return True


async def process_media(task: TriggerModerationTask) -> MediaResult:
    """Обработать медиа: JPEG для vision (photo/video/video_note/sticker).

    SPEECH_TYPES не обрабатываются: распознавания речи нет, модерируются только подпись и ссылки.
    """
    empty = MediaResult()
    if not task.file_id or not task.file_type:
        return empty
    if task.file_type not in ("photo", "sticker", *VIDEO_TYPES):
        return empty

    file_url = await get_telegram_file_url(task.file_id)
    if not file_url:
        logger.warning(f"Failed to get file URL for trigger {task.trigger_id}")
        return empty
    if file_url.lower().endswith(".tgs"):
        logger.warning(f"Skipping TGS sticker for trigger {task.trigger_id}")
        return empty

    is_video = task.file_type in VIDEO_TYPES or (task.file_type == "sticker" and file_url.lower().endswith(".webm"))

    if is_video:
        with tempfile.TemporaryDirectory() as tmp_dir:
            video_path = Path(tmp_dir) / "video"
            if not await download_file_to_path(file_url, str(video_path)):
                logger.warning(f"Failed to download video for trigger {task.trigger_id}")
                return empty
            frames = await extract_frames_from_video_path(video_path)
            image = None
            if frames:
                combined = combine_frames_horizontal(frames) if len(frames) > 1 else frames[0]
                if combined:
                    image = await resize_image(combined, ensure_jpeg=True)
            return MediaResult(image=image)

    # photo / webp-sticker
    data = await download_file(file_url)
    if not data:
        logger.warning(f"Failed to download file for trigger {task.trigger_id}")
        return empty
    image = await resize_image(data, ensure_jpeg=True)
    return MediaResult(image=image)


async def _register_trust_outcome(session: AsyncSession, chat_id: int, *, flagged: bool, silent: bool) -> None:
    """Учесть исход модерации в репутации чата (см. chat_trust_service).

    Это побочный учёт, а не основная работа воркера — сбой не должен ронять обработку.
    """
    try:
        await register_moderation_outcome(session, chat_id, flagged=flagged, silent=silent)
    except Exception as e:
        logger.warning("Failed to register moderation outcome for chat %s: %s", chat_id, e)


async def handle_moderation_result(
    session: AsyncSession,
    trigger: Trigger,
    result: ModerationLLMResult | None,
    silent: bool = False,
    redirect_chain: list[str] | None = None,
    llm_used: bool = True,
) -> None:
    """Обновить статус триггера на основе результата модерации.

    If silent=True, don't publish alerts to moderation channel (bulk remoderation).

    llm_used=False -- исход получен БЕЗ реального вызова LLM (bypass из-за отсутствия
    распознаваемого содержимого, см. app/worker/main.py). Такой Safe-исход не должен
    накручивать стрик доверия чата -- иначе чат можно бесплатно довести до авто-доверия
    пустыми триггерами. Flagged-исход обнуляет стрик НЕЗАВИСИМО от llm_used -- обнуление
    защитная операция, её нельзя пропускать.

    Учёт репутации (register_moderation_outcome) считается только при ПЕРВИЧНОЙ
    модерации -- если прежний статус триггера был PENDING. Иначе повторная доставка
    сообщения из очереди (потерянный ack) удвоила бы счёт одного и того же исхода.
    """
    trigger_id = trigger.id
    chat_id = trigger.chat_id
    previous_status = trigger.moderation_status
    is_primary_moderation = previous_status == ModerationStatus.PENDING

    await valkey.delete(f"trigger_processing:{trigger_id}")

    if not result:
        trigger.moderation_status = ModerationStatus.FLAGGED
        trigger.moderation_reason = "AI Error"
        await add_history_step(
            session,
            trigger_id,
            ModerationStep.AUTO_ERROR,
            details={"error": "AI failed to process"},
        )
        # Учёт репутации коммитит сессию сам -- статус триггера уходит в той же
        # транзакции (см. app/services/chat_trust_service.py и defect #4 ревью).
        if is_primary_moderation:
            await _register_trust_outcome(session, chat_id, flagged=True, silent=silent)
        else:
            await session.commit()
        await invalidate_triggers_cache(chat_id)

        if not silent and await session.get(Trigger, trigger_id):
            alert = ModerationAlert(
                trigger_id=trigger_id,
                chat_id=chat_id,
                category="Error",
                reasoning="AI failed to process",
                redirect_chain=redirect_chain,
            )
            await broker.publish(alert, "q.moderation.alerts", persist=True)
            await add_history_step(session, trigger_id, ModerationStep.ALERT_SENT)
            await session.commit()
        elif not await session.get(Trigger, trigger_id):
            logger.warning(f"Trigger {trigger_id} was deleted during moderation, skipping alert")
        return

    # Чат под наблюдением: Safe-вердикт уходит модераторам как FLAGGED. Тихая
    # перемодерация старых триггеров алертов не шлёт и вердикт не меняет.
    watch_reason = None
    if result.category == "Safe" and not silent:
        watch_reason = await get_watch_reason(session, chat_id)
    if watch_reason is not None:
        category = WATCH_CATEGORY
        reasoning = f"Чат под наблюдением: {watch_reason}\nЗаключение модели: {result.reasoning}"
        moderation_reason = reasoning
    else:
        category = result.category
        reasoning = result.reasoning
        moderation_reason = f"{result.category}: {result.reasoning}"

    if result.category == "Safe" and watch_reason is None:
        trigger.moderation_status = ModerationStatus.SAFE
        trigger.moderation_reason = result.reasoning
        trigger.moderation_category = result.category
        trigger.moderation_confidence = result.confidence
        await add_history_step(
            session,
            trigger_id,
            ModerationStep.AUTO_APPROVED,
            details={"reasoning": result.reasoning},
        )
        if llm_used and is_primary_moderation:
            await _register_trust_outcome(session, chat_id, flagged=False, silent=silent)
        else:
            await session.commit()
        await invalidate_triggers_cache(chat_id)
        logger.info(f"Trigger {trigger_id} marked as Safe. Reasoning: {result.reasoning}")
    else:
        trigger.moderation_status = ModerationStatus.FLAGGED
        trigger.moderation_reason = moderation_reason
        trigger.moderation_category = category
        trigger.moderation_confidence = result.confidence
        await add_history_step(
            session,
            trigger_id,
            ModerationStep.AUTO_FLAGGED,
            details={
                "category": category,
                "confidence": result.confidence,
                "reasoning": reasoning,
            },
        )
        if is_primary_moderation:
            await _register_trust_outcome(session, chat_id, flagged=True, silent=silent)
        else:
            await session.commit()
        await invalidate_triggers_cache(chat_id)

        if not silent and await session.get(Trigger, trigger_id):
            alert = ModerationAlert(
                trigger_id=trigger_id,
                chat_id=chat_id,
                category=category,
                confidence=result.confidence,
                reasoning=reasoning,
                redirect_chain=redirect_chain,
            )
            await broker.publish(alert, "q.moderation.alerts", persist=True)
            await add_history_step(session, trigger_id, ModerationStep.ALERT_SENT)
            await session.commit()
        logger.info(f"Trigger {trigger_id} flagged as {category}. Reasoning: {reasoning}")
