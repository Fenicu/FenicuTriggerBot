"""Карточки в канале модерации: учёт отправленных и их закрытие по решениям."""

import html
import logging

from aiogram.types import Message
from sqlalchemy import func, update
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.core.broker import broker
from app.core.database import engine
from app.core.i18n import ROOT_LOCALE, translator_hub
from app.db.models.moderation_card import ModerationCard, ModerationCardKind
from app.db.models.user import User
from app.schemas.moderation import ModerationCardUpdate

logger = logging.getLogger(__name__)

CARD_UPDATES_QUEUE = "q.moderation.card_updates"

# Своя сессия: учёт карточки не зависит от транзакции вызывающего кода
_session_factory = async_sessionmaker(engine, expire_on_commit=False)


def actor_name(user: User) -> str:
    """Подпись модератора в строке статуса: как у кнопок — username, иначе имя."""
    full_name = " ".join(part for part in (user.first_name, user.last_name) if part)
    return user.username or full_name or f"id {user.id}"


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


async def publish_card_update(card_update: ModerationCardUpdate) -> None:
    """Сообщить подписчику бота, что открытые карточки пора закрыть. Не ждёт Telegram."""
    try:
        await broker.publish(card_update, CARD_UPDATES_QUEUE, persist=True)
    except Exception:
        logger.exception("Failed to publish moderation card update %s", card_update.model_dump())


def _open_cards_scope(card_update: ModerationCardUpdate) -> list:
    conditions = [ModerationCard.is_open.is_(True)]
    if card_update.action == "chat_banned":
        conditions.append(ModerationCard.chat_id == card_update.chat_id)
        return conditions
    if card_update.action == "watch_cleared":
        # Снятие наблюдения не решает судьбу отмеченных триггеров чата
        conditions.append(ModerationCard.chat_id == card_update.chat_id)
        conditions.append(ModerationCard.kind == ModerationCardKind.CHAT_WATCH)
        return conditions
    conditions.append(ModerationCard.kind == ModerationCardKind.TRIGGER)
    if card_update.trigger_id is not None:
        conditions.append(ModerationCard.trigger_id == card_update.trigger_id)
    else:
        conditions.append(ModerationCard.chat_id == card_update.chat_id)
    return conditions


async def claim_open_cards(card_update: ModerationCardUpdate, status: str) -> list[ModerationCard]:
    """Атомарно закрыть открытые карточки решения и вернуть их для правки.

    Закрытие до правки не даёт двум решениям править одну карточку одновременно;
    неудавшуюся правку откатывает reopen_card.
    """
    stmt = (
        update(ModerationCard)
        .where(*_open_cards_scope(card_update))
        .values(is_open=False, closed_at=func.now(), final_status=status)
        .returning(ModerationCard)
        .execution_options(synchronize_session=False)
    )
    async with _session_factory() as session:
        cards = list((await session.execute(stmt)).scalars())
        await session.commit()
    return sorted(cards, key=lambda c: c.id)


async def reopen_card(card_id: int) -> None:
    """Вернуть карточку в открытые: правка не удалась, её закроет следующее решение."""
    stmt = (
        update(ModerationCard)
        .where(ModerationCard.id == card_id)
        .values(is_open=True, closed_at=None, final_status=None)
    )
    try:
        async with _session_factory() as session:
            await session.execute(stmt)
            await session.commit()
    except Exception:
        logger.exception("Failed to reopen moderation card %s", card_id)


async def close_card(channel_id: int, message_id: int, status: str) -> None:
    """Закрыть карточку, на которой нажали кнопку: её правит сам обработчик кнопки."""
    stmt = (
        update(ModerationCard)
        .where(
            ModerationCard.channel_id == channel_id,
            ModerationCard.message_id == message_id,
            ModerationCard.is_open.is_(True),
        )
        .values(is_open=False, closed_at=func.now(), final_status=status)
    )
    try:
        async with _session_factory() as session:
            await session.execute(stmt)
            await session.commit()
    except Exception:
        logger.exception("Failed to close moderation card %s/%s", channel_id, message_id)


def render_card_status(card_update: ModerationCardUpdate) -> str:
    """Строка статуса, которую получит карточка: как у кнопок, с экранированным именем."""
    i18n = translator_hub.get_translator_by_locale(ROOT_LOCALE)
    actor = card_update.actor
    user = html.escape(actor) if actor else i18n.moderation.card.status.unknown.actor()

    match card_update.action:
        case "approved":
            text = i18n.moderation.card.status.approved(user=user)
        case "deleted":
            text = i18n.moderation.card.status.deleted(user=user)
        case "deleted_in_chat":
            return _strip_isolation(i18n.moderation.card.status.removed.by.chat())
        case "requeued" if card_update.actor:
            text = i18n.moderation.card.status.requeued(user=user)
        case "requeued":
            text = i18n.moderation.card.status.requeued.auto()
        case "chat_banned":
            text = i18n.moderation.card.status.chat.banned(user=user)
        case "watch_cleared":
            text = i18n.moderation.card.status.watch.cleared(user=user)

    if card_update.via_admin:
        text = f"{text} {i18n.moderation.card.status.via.admin()}"
    return _strip_isolation(text)


def _strip_isolation(text: str) -> str:
    # Fluent оборачивает подстановки в FSI/PDI — в карточке они лишние
    return text.replace("\u2068", "").replace("\u2069", "")
