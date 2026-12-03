"""Карточки в канале модерации: учёт отправленных и их закрытие по решениям."""

import logging

from aiogram.types import Message
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.core.database import engine
from app.db.models.moderation_card import ModerationCard, ModerationCardKind

logger = logging.getLogger(__name__)

# Своя сессия: учёт карточки не зависит от транзакции вызывающего кода
_session_factory = async_sessionmaker(engine, expire_on_commit=False)


async def record_card(
    *,
    kind: ModerationCardKind,
    chat_id: int,
    trigger_id: int | None,
    message: Message | None,
    html: str,
    media_file_id: str | None = None,
    media_type: str | None = None,
) -> None:
    """Запомнить отправленную карточку. Сбой учёта только логируется."""
    if message is None:
        return
    try:
        async with _session_factory() as session:
            session.add(
                ModerationCard(
                    kind=kind,
                    chat_id=chat_id,
                    trigger_id=trigger_id,
                    channel_id=message.chat.id,
                    message_id=message.message_id,
                    html=html,
                    media_file_id=media_file_id,
                    media_type=media_type,
                )
            )
            await session.commit()
    except Exception:
        logger.exception("Failed to record moderation card for chat %s trigger %s", chat_id, trigger_id)
