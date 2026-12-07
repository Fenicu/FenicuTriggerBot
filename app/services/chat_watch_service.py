"""Наблюдение за чатами, подозреваемыми в торговле наркотиками.

Чат ставится на наблюдение автоматически по двум сигналам — подозрительное имя
автора триггера (шаблоны в таблице watch_name_patterns) и автор-рецидивист (его отмеченный
триггер лежит в забаненном чате) — либо вручную модератором. Пока чат под
наблюдением, создание триггеров не пропускает модерацию, авто-доверие не
выдаётся, а Safe-вердикт воркера превращается в FLAGGED с алертом.
Снятое модератором наблюдение (CLEARED) автоматически не возвращается.
"""

import asyncio
import html
import logging
import time

from aiogram.exceptions import TelegramRetryAfter
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, InputRichMessage
from faststream.exceptions import NackMessage
from sqlalchemy import (
    ColumnElement,
    Integer,
    Select,
    and_,
    case,
    cast,
    exists,
    func,
    literal,
    or_,
    select,
    text,
    update,
)
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.bot.instance import bot
from app.core.broker import broker
from app.core.config import settings
from app.core.database import engine
from app.core.i18n import ROOT_LOCALE, translator_hub
from app.db.models.chat import BannedChat, Chat, ChatWatchStatus
from app.db.models.moderation_card import ModerationCardKind
from app.db.models.moderation_history import ModerationHistory, ModerationStep
from app.db.models.settings_audit import SettingsAuditLog
from app.db.models.trigger import ModerationStatus, Trigger
from app.db.models.user import User
from app.db.models.watch_pattern import WatchNamePattern
from app.schemas.moderation import ChatWatchCardTask, ModerationCardUpdate
from app.services.chat_trust_service import revoke_auto_trust
from app.services.deeplink_service import build_chat_deeplink
from app.services.moderation_card_service import publish_card_update, record_card

logger = logging.getLogger(__name__)

# Карточка шлётся после commit вызывающего кода: отдельная сессия не зависит от его транзакции
_session_factory = async_sessionmaker(engine, expire_on_commit=False)

# Категория триггера, отправленного модераторам только из-за наблюдения за чатом
WATCH_CATEGORY = "Watch"
# Очередь карточек наблюдения: их шлёт подписчик бота, а не путь запроса/кнопки
WATCH_CARDS_QUEUE = "q.moderation.watch_cards"

_AI_ERROR_REASON = "AI Error"
# Причина бана из карточки модерации: "Banned via moderation trigger <id> by <user>"
# Свободный текст причины не должен ронять запрос: число длиннее int не разбираем.
_CARD_BAN_TRIGGER_RE = r"moderation trigger ([0-9]{1,9})"
# Служебные личности Telegram, общие для всех чатов: анонимный админ, сообщения от имени канала, уведомления
TELEGRAM_SERVICE_USER_IDS = (1087968824, 136817688, 777000)


# ── подозрительные имена ─────────────────────────────────────────────────────

# Шаблоны, которыми миграция засевает watch_name_patterns (копия в f4c1a9e7b2d6)
DEFAULT_NAME_PATTERNS = (
    r"(ищу|нужн[а-я]*|требу[а-я]*)\s*(курьер|админ|кладм|минер|минёр|склад|сотрудник)",
    r"кладмен",
    r"закладк",
)

# Бот, API и воркер — разные процессы: правка из админки сбрасывает кэш только у API,
# остальные подхватывают её по истечении TTL
NAME_PATTERNS_CACHE_TTL = 30.0
# Потолок на один regex-запрос к Postgres: катастрофический шаблон не должен
# занимать соединение и вебхук дольше нескольких секунд.
PATTERN_QUERY_TIMEOUT_MS = 3000
# "loaded_at" -> время загрузки, "patterns" -> включённые шаблоны
_patterns_cache: dict[str, object] = {}


def invalidate_name_patterns() -> None:
    """Сбросить кэш включённых шаблонов в этом процессе."""
    _patterns_cache.clear()


async def get_name_patterns(session: AsyncSession) -> tuple[str, ...]:
    """Включённые шаблоны подозрительных имён (кэш на NAME_PATTERNS_CACHE_TTL секунд)."""
    now = time.monotonic()
    loaded_at = _patterns_cache.get("loaded_at")
    if isinstance(loaded_at, float) and now - loaded_at < NAME_PATTERNS_CACHE_TTL:
        return _patterns_cache["patterns"]  # type: ignore[return-value]
    stmt = select(WatchNamePattern.pattern).where(WatchNamePattern.is_enabled.is_(True)).order_by(WatchNamePattern.id)
    patterns = tuple((await session.execute(stmt)).scalars().all())
    _patterns_cache.update(loaded_at=now, patterns=patterns)
    return patterns


def name_text(first_name: str | None, last_name: str | None, username: str | None) -> str:
    return " ".join(part for part in (first_name, last_name, username) if part)


def user_name_sql() -> ColumnElement[str]:
    return func.concat_ws(" ", User.first_name, User.last_name, User.username)


def suspicious_name_clause(patterns: tuple[str, ...] | list[str]) -> ColumnElement[bool]:
    """Условие «имя совпало с шаблоном» — единственный движок проверки, Postgres ~*."""
    if not patterns:
        return User.id.is_(None)
    name = user_name_sql()
    return or_(*(name.op("~*")(p) for p in patterns))


def matched_pattern_column(patterns: tuple[str, ...] | list[str]) -> ColumnElement[str | None]:
    """Первый совпавший шаблон (в порядке списка) для строки имени пользователя."""
    if not patterns:
        return literal(None)
    name = user_name_sql()
    return case(*[(name.op("~*")(p), literal(p)) for p in patterns], else_=None)


def author_display_name(first_name: str | None, last_name: str | None, username: str | None, user_id: int) -> str:
    """Подпись автора для причины наблюдения: "Имя Фамилия @username (id N)"."""
    parts = [p for p in (first_name, last_name) if p]
    if username:
        parts.append(f"@{username}")
    if not parts:
        return f"id {user_id}"
    return f"{' '.join(parts)} (id {user_id})"


def _user_label(user: User | None, user_id: int) -> str:
    if user is None:
        return f"id {user_id}"
    return author_display_name(user.first_name, user.last_name, user.username, user_id)


def _chat_label(chat_id: int, title: str | None) -> str:
    return f"«{title}» ({chat_id})" if title else str(chat_id)


def name_reason(user: User) -> str:
    """Причина наблюдения по сигналу «подозрительное имя»."""
    return f"подозрительное имя автора триггера: {_user_label(user, user.id)}"


def offense_reason(user: User | None, user_id: int, banned_chat_id: int, banned_title: str | None) -> str:
    """Причина наблюдения по сигналу «автор-рецидивист»."""
    return (
        f"автор триггера {_user_label(user, user_id)} оставлял отмеченные триггеры "
        f"в забаненном чате {_chat_label(banned_chat_id, banned_title)}"
    )


# ── рецидивисты ──────────────────────────────────────────────────────────────


def _offending_trigger_clause() -> ColumnElement[bool]:
    """Триггер (в т.ч. удалённый) делает автора нарушителем, если его чат забанен и

    - он FLAGGED не из-за сбоя модели, или
    - именно на нём модератор забанил чат из карточки модерации.
    """
    referenced_id = cast(func.substring(BannedChat.reason, _CARD_BAN_TRIGGER_RE), Integer)
    banned_from_card = exists().where(
        ModerationHistory.trigger_id == Trigger.id,
        ModerationHistory.step == ModerationStep.MANUAL_BANNED,
    )
    return and_(
        Trigger.created_by.is_not(None),
        Trigger.created_by != 0,
        Trigger.created_by.not_in(TELEGRAM_SERVICE_USER_IDS),
        or_(
            and_(
                Trigger.moderation_status == ModerationStatus.FLAGGED,
                func.coalesce(Trigger.moderation_reason, "") != _AI_ERROR_REASON,
                # Watch-флаг — правильный Safe-вердикт «наблюдаемого» чата, а не нарушение автора
                func.coalesce(Trigger.moderation_category, "") != WATCH_CATEGORY,
            ),
            Trigger.id == referenced_id,
            banned_from_card,
        ),
    )


def offenses_stmt() -> Select:
    """(author_id, banned_chat_id, banned_chat_title) по всем нарушениям."""
    return (
        select(Trigger.created_by, Trigger.chat_id, Chat.title)
        .join(BannedChat, BannedChat.chat_id == Trigger.chat_id)
        .join(Chat, Chat.id == Trigger.chat_id)
        .where(_offending_trigger_clause())
    )


async def find_offense(session: AsyncSession, user_id: int) -> tuple[int, str | None] | None:
    """Забаненный чат (id, title), где автор оставил отмеченный триггер, или None."""
    stmt = offenses_stmt().where(Trigger.created_by == user_id).order_by(Trigger.id.desc()).limit(1)
    row = (await session.execute(stmt)).first()
    if row is None:
        return None
    return row[1], row[2]


async def patterns_for_users(
    session: AsyncSession, user_ids: list[int], patterns: tuple[str, ...] | list[str]
) -> dict[int, str | None]:
    """Какой шаблон совпал у каждого пользователя — тем же SQL-условием, что и списки."""
    if not patterns or not user_ids:
        return {}
    stmt = select(User.id, matched_pattern_column(patterns)).where(User.id.in_(user_ids))
    return {user_id: pattern for user_id, pattern in (await session.execute(stmt)).all()}


async def _matched_pattern_for_user(
    session: AsyncSession, user_id: int, patterns: tuple[str, ...] | list[str]
) -> str | None:
    """Шаблон, совпавший с именем пользователя, через Postgres (с таймаутом запроса)."""
    if not patterns:
        return None
    # SAVEPOINT: QueryCanceled/ошибка Postgres не отменяет транзакцию вызывающего
    try:
        async with session.begin_nested():
            await session.execute(text(f"SET LOCAL statement_timeout = {PATTERN_QUERY_TIMEOUT_MS}"))
            return await session.scalar(select(matched_pattern_column(patterns)).where(User.id == user_id))
    except DBAPIError:
        logger.warning("Name pattern check timed out or failed for user %s", user_id, exc_info=True)
        return None


async def author_watch_reason(session: AsyncSession, user_id: int) -> str | None:
    """Причина поставить чат на наблюдение из-за автора триггера, или None."""
    if user_id in TELEGRAM_SERVICE_USER_IDS:
        return None

    user = await session.get(User, user_id)
    patterns = await get_name_patterns(session)
    if user is not None and await _matched_pattern_for_user(session, user_id, patterns) is not None:
        return name_reason(user)

    offense = await find_offense(session, user_id)
    if offense is not None:
        return offense_reason(user, user_id, *offense)
    return None


# ── состояние наблюдения ─────────────────────────────────────────────────────


async def get_watch_reason(session: AsyncSession, chat_id: int) -> str | None:
    """Причина наблюдения, если чат сейчас под наблюдением, иначе None."""
    row = (await session.execute(select(Chat.watch_status, Chat.watch_reason).where(Chat.id == chat_id))).first()
    if row is None or row.watch_status != ChatWatchStatus.WATCHED:
        return None
    return row.watch_reason or ""


async def _record_audit(
    session: AsyncSession, chat_id: int, actor_id: int, old_status: str | None, new_status: str, reason: str | None
) -> None:
    changes = [{"field": "watch_status", "old": old_status, "new": new_status}]
    if reason is not None:
        changes.append({"field": "watch_reason", "old": None, "new": reason})
    session.add(SettingsAuditLog(chat_id=chat_id, user_id=actor_id, section="other", changes=changes))


async def watch_chat(session: AsyncSession, chat_id: int, reason: str, *, actor_id: int | None = None) -> bool:
    """Поставить чат на наблюдение. True — чат только что поставлен.

    Без actor_id (автоматика) не трогает снятые модератором и забаненные чаты.
    Коммитит сессию сама, затем снимает авто-доверие и публикует карточку чата.
    """
    previous = await session.scalar(select(Chat.watch_status).where(Chat.id == chat_id))

    conditions = [Chat.id == chat_id, Chat.watch_status.is_distinct_from(ChatWatchStatus.WATCHED)]
    if actor_id is None:
        conditions.append(Chat.watch_status.is_(None))
        conditions.append(~exists().where(BannedChat.chat_id == chat_id))
    stmt = (
        update(Chat)
        .where(*conditions)
        .values(watch_status=ChatWatchStatus.WATCHED, watch_reason=reason, watched_at=func.now())
        .returning(Chat.id)
        .execution_options(synchronize_session=False)
    )
    if (await session.execute(stmt)).first() is None:
        await session.commit()
        return False

    if actor_id is not None:
        await _record_audit(session, chat_id, actor_id, previous, ChatWatchStatus.WATCHED, reason)
    await session.commit()
    logger.info("chat %s put under watch: %s", chat_id, reason)

    try:
        await revoke_auto_trust(session, chat_id, reason="чат поставлен на наблюдение")
    except Exception as e:
        logger.warning("Failed to revoke auto trust for watched chat %s: %s", chat_id, e)
    await publish_chat_watch_card(chat_id)
    return True


async def clear_watch(
    session: AsyncSession,
    chat_id: int,
    *,
    actor_id: int | None = None,
    actor: str | None = None,
    via_admin: bool = False,
    notify_cards: bool = True,
) -> bool:
    """Снять наблюдение: чат помечается CLEARED. True — состояние изменилось.

    Открытые карточки наблюдения за чатом закрываются; notify_cards=False — их закрывает вызывающий.
    """
    previous = await session.scalar(select(Chat.watch_status).where(Chat.id == chat_id))
    # Снимать можно только наблюдение: NULL (никогда не наблюдался) не становится
    # CLEARED, иначе случайный unwatch навсегда запрещает автоматическое наблюдение.
    stmt = (
        update(Chat)
        .where(Chat.id == chat_id, Chat.watch_status == ChatWatchStatus.WATCHED)
        .values(watch_status=ChatWatchStatus.CLEARED)
        .returning(Chat.id)
        .execution_options(synchronize_session=False)
    )
    if (await session.execute(stmt)).first() is None:
        await session.commit()
        return False
    if actor_id is not None:
        await _record_audit(session, chat_id, actor_id, previous, ChatWatchStatus.CLEARED, None)
    await session.commit()
    logger.info("chat %s watch cleared by %s", chat_id, actor_id)
    if notify_cards:
        await publish_card_update(
            ModerationCardUpdate(action="watch_cleared", chat_id=chat_id, actor=actor, via_admin=via_admin)
        )
    return True


async def ensure_watch_for_author(session: AsyncSession, chat_id: int, user_id: int | None) -> bool:
    """Проверить сигналы по автору нового триггера. True — чат (теперь) под наблюдением."""
    status = await session.scalar(select(Chat.watch_status).where(Chat.id == chat_id))
    if status == ChatWatchStatus.WATCHED:
        return True
    if status == ChatWatchStatus.CLEARED or not user_id:
        return False

    reason = await author_watch_reason(session, user_id)
    if reason is None:
        return False
    await watch_chat(session, chat_id, reason)
    return await get_watch_reason(session, chat_id) is not None


async def ensure_watch_for_author_isolated(chat_id: int, user_id: int | None) -> bool:
    """Проверка автора в своей сессии: не коммитит и не откатывает сессию вызывающего."""
    async with _session_factory() as session:
        return await ensure_watch_for_author(session, chat_id, user_id)


async def watch_chats_of_offenders(session: AsyncSession, banned_chat_id: int) -> list[int]:
    """После бана чата поставить на наблюдение другие чаты его нарушителей.

    Берутся незабаненные и не снятые с наблюдения чаты, где у нарушителя есть
    неудалённые триггеры. Возвращает id чатов, поставленных на наблюдение.
    """
    offenders = offenses_stmt().where(Trigger.chat_id == banned_chat_id).subquery()
    banned_title = await session.scalar(select(Chat.title).where(Chat.id == banned_chat_id))

    stmt = (
        select(Trigger.chat_id, func.min(Trigger.created_by))
        .join(Chat, Chat.id == Trigger.chat_id)
        .where(
            Trigger.created_by.in_(select(offenders.c.created_by)),
            Trigger.is_deleted.is_(False),
            Trigger.chat_id != banned_chat_id,
            Chat.watch_status.is_(None),
            ~exists().where(BannedChat.chat_id == Trigger.chat_id),
        )
        .group_by(Trigger.chat_id)
        .order_by(Trigger.chat_id)
    )
    targets = (await session.execute(stmt)).all()

    watched: list[int] = []
    for chat_id, author_id in targets:
        user = await session.get(User, author_id)
        reason = offense_reason(user, author_id, banned_chat_id, banned_title)
        if await watch_chat(session, chat_id, reason):
            watched.append(chat_id)
    return watched


async def _count_active_triggers(session: AsyncSession, chat_id: int) -> int:
    stmt = select(func.count(Trigger.id)).where(Trigger.chat_id == chat_id, Trigger.is_deleted.is_(False))
    return await session.scalar(stmt) or 0


async def build_chat_watch_card(session: AsyncSession, chat_id: int) -> tuple[str, InlineKeyboardMarkup] | None:
    """Rich-HTML и клавиатура карточки чата под наблюдением; None, если чата нет."""
    row = (await session.execute(select(Chat.title, Chat.watch_reason).where(Chat.id == chat_id))).first()
    if row is None:
        return None
    triggers = await _count_active_triggers(session, chat_id)

    i18n = translator_hub.get_translator_by_locale(ROOT_LOCALE)
    text = i18n.chat.watch.card(
        title=html.escape(row.title or "—", quote=False),
        chat_id=str(chat_id),
        reason=html.escape(row.watch_reason or "—", quote=False),
        triggers=triggers,
    )
    # Fluent оборачивает подстановки в FSI/PDI — из id в <code> они попадут в буфер обмена
    text = text.replace("\u2068", "").replace("\u2069", "")

    keyboard: list[list[InlineKeyboardButton]] = []
    try:
        deeplink = await build_chat_deeplink(chat_id)
    except Exception as e:
        logger.warning("Failed to build chat deeplink for chat %s: %s", chat_id, e)
        deeplink = None
    if deeplink is not None:
        keyboard.append([InlineKeyboardButton(text=i18n.btn.open.admin(), url=deeplink)])
    keyboard.append([InlineKeyboardButton(text=i18n.btn.ban.chat(), callback_data=f"cw_ban:{chat_id}")])
    keyboard.append([InlineKeyboardButton(text=i18n.btn.unwatch.chat(), callback_data=f"cw_clear:{chat_id}")])
    return text, InlineKeyboardMarkup(inline_keyboard=keyboard)


async def publish_chat_watch_card(chat_id: int) -> None:
    """Поставить карточку чата под наблюдением в durable-очередь.

    Отправляет её подписчик бота: путь запроса и кнопка не ждут Telegram.
    """
    try:
        await broker.publish(ChatWatchCardTask(chat_id=chat_id), WATCH_CARDS_QUEUE, persist=True)
    except Exception:
        logger.exception("Failed to publish chat watch card task for chat %s", chat_id)


async def send_chat_watch_card(chat_id: int) -> None:
    """Опубликовать карточку чата под наблюдением в канале модерации.

    Вызывается подписчиком очереди. Повторный flood wait возвращает задачу в
    очередь; прочие сбои только логируются и не откатывают наблюдение.
    """
    try:
        async with _session_factory() as session:
            card = await build_chat_watch_card(session, chat_id)
        if card is None:
            return
        text, keyboard = card
        rich_message = InputRichMessage(html=text)
        try:
            sent = await bot.send_rich_message(
                chat_id=settings.MODERATION_CHANNEL_ID, rich_message=rich_message, reply_markup=keyboard
            )
        except TelegramRetryAfter as exc:
            await asyncio.sleep(exc.retry_after)
            try:
                sent = await bot.send_rich_message(
                    chat_id=settings.MODERATION_CHANNEL_ID, rich_message=rich_message, reply_markup=keyboard
                )
            except TelegramRetryAfter as retry_exc:
                raise NackMessage(requeue=True) from retry_exc
    except NackMessage:
        raise
    except Exception as e:
        logger.warning("Failed to send chat watch card for chat %s: %s", chat_id, e)
        return
    await record_card(kind=ModerationCardKind.CHAT_WATCH, chat_id=chat_id, trigger_id=None, message=sent, html=text)
