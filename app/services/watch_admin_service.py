"""Данные страницы «Наблюдение» в админке: очередь, поиск, предпросмотр шаблонов, backfill."""

import asyncio
import json
import logging
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Literal

from sqlalchemy import ColumnElement, Select, and_, exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import settings
from app.core.database import engine
from app.core.valkey import valkey
from app.db.models.chat import BannedChat, Chat, ChatWatchStatus
from app.db.models.settings_audit import SettingsAuditLog
from app.db.models.trigger import ModerationStatus, Trigger
from app.db.models.user import User
from app.db.models.user_chat import UserChat
from app.services.chat_watch_backfill import DEFAULT_DELAY_SECONDS, Candidate, apply_candidates, collect_candidates
from app.services.watch_rules_service import PatternError, pattern_user_counts
from app.services.chat_watch_service import (
    TELEGRAM_SERVICE_USER_IDS,
    find_offense,
    get_name_patterns,
    offense_reason,
    offenses_stmt,
    patterns_for_users,
    suspicious_name_clause,
    watch_chat,
)

logger = logging.getLogger(__name__)

_session_factory = async_sessionmaker(engine, expire_on_commit=False)

QueueFilter = Literal["pending", "watched", "cleared"]

BACKFILL_PROGRESS_KEY = "watch_backfill_progress"
BACKFILL_LOCK_KEY = "watch_backfill_lock"
BACKFILL_TTL_SECONDS = 7200
# Короткий TTL замка + heartbeat на каждом шаге: после жёсткого падения API
# новый запуск не ждёт два часа, а зависший прогон не теряет замок.
BACKFILL_LOCK_TTL_SECONDS = 60
BACKFILL_DELAY_SECONDS = DEFAULT_DELAY_SECONDS

# Страница наблюдения тяжёлая: счётчики и совпадения по 88k пользователей кэшируются
WATCH_SUMMARY_CACHE_KEY = "watch:summary"
WATCH_PATTERN_COUNTS_CACHE_KEY = "watch:pattern_counts"
WATCH_CACHE_TTL_SECONDS = 60
PREVIEW_SAMPLES = 10
USER_CHATS_LIMIT = 20
DRY_RUN_MAX_ITEMS = 200
# Ниже этого числа пользователей доля от базы не показательна — работает только абсолютный лимит
BROAD_PATTERN_MIN_TOTAL = 100

# Ссылки на фоновые задачи, чтобы их не собрал GC до завершения
background_tasks: set[asyncio.Task] = set()


def actor_label(user_id: int | None, username: str | None, first_name: str | None) -> str | None:
    if user_id is None:
        return None
    if username:
        return f"@{username}"
    return first_name or f"id {user_id}"


def _not_banned(chat_id_column: ColumnElement[int]) -> ColumnElement[bool]:
    return ~exists().where(BannedChat.chat_id == chat_id_column)


def _is_banned(chat_id_column: ColumnElement[int]) -> ColumnElement[bool]:
    return exists().where(BannedChat.chat_id == chat_id_column)


def _trigger_count(*conditions: ColumnElement[bool]) -> ColumnElement[int]:
    stmt = select(func.count(Trigger.id)).where(Trigger.chat_id == Chat.id, Trigger.is_deleted.is_(False), *conditions)
    return stmt.correlate(Chat).scalar_subquery()


def _pending_count() -> ColumnElement[int]:
    return _trigger_count(Trigger.moderation_status == ModerationStatus.FLAGGED)


# ── очередь ──────────────────────────────────────────────────────────────────


@dataclass
class QueueItem:
    chat_id: int
    title: str | None
    username: str | None
    photo_id: str | None
    watch_status: str | None
    watch_reason: str | None
    watched_at: datetime | None
    triggers_total: int
    triggers_new: int
    triggers_pending: int
    watched_by: str | None = None
    cleared_by: str | None = None
    cleared_at: datetime | None = None


@dataclass
class Summary:
    pending: int
    watched: int
    cleared: int
    offenders: int
    suspicious_users: int


def _queue_conditions(queue_filter: QueueFilter) -> list[ColumnElement[bool]]:
    if queue_filter == "cleared":
        return [Chat.watch_status == ChatWatchStatus.CLEARED, _not_banned(Chat.id)]
    conditions = [Chat.watch_status == ChatWatchStatus.WATCHED, _not_banned(Chat.id)]
    if queue_filter == "pending":
        conditions.append(_pending_count() > 0)
    return conditions


async def invalidate_watch_cache() -> None:
    """Сбросить кэш счётчиков страницы наблюдения (после правки шаблонов)."""
    try:
        await valkey.delete(WATCH_SUMMARY_CACHE_KEY, WATCH_PATTERN_COUNTS_CACHE_KEY)
    except Exception:
        logger.warning("Failed to invalidate watch cache", exc_info=True)


async def _cached_json(key: str) -> dict | list | None:
    try:
        raw = await valkey.get(key)
    except Exception:
        logger.warning("Failed to read watch cache key %s", key, exc_info=True)
        return None
    if not raw:
        return None
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return None


async def _store_json(key: str, value: dict | list) -> None:
    try:
        await valkey.set(key, json.dumps(value, default=str), ex=WATCH_CACHE_TTL_SECONDS)
    except Exception:
        logger.warning("Failed to store watch cache key %s", key, exc_info=True)


async def pattern_counts_cached(session: AsyncSession, patterns: list[str]) -> list[int]:
    """Число совпадений по шаблонам одним запросом с кэшем на минуту."""
    if not patterns:
        return []
    cached = await _cached_json(WATCH_PATTERN_COUNTS_CACHE_KEY)
    if isinstance(cached, dict) and cached.get("patterns") == patterns:
        counts = cached.get("counts")
        if isinstance(counts, list) and len(counts) == len(patterns):
            return [int(c) for c in counts]
    counts = await pattern_user_counts(session, patterns)
    await _store_json(WATCH_PATTERN_COUNTS_CACHE_KEY, {"patterns": patterns, "counts": counts})
    return counts


async def get_summary(session: AsyncSession) -> Summary:
    """Счётчики фильтров очереди и вкладок поиска (кэш на минуту)."""
    cached = await _cached_json(WATCH_SUMMARY_CACHE_KEY)
    if isinstance(cached, dict):
        try:
            return Summary(**cached)
        except TypeError:
            pass

    pending = _pending_count()
    queue_row = (
        await session.execute(
            select(
                func.count().filter(and_(Chat.watch_status == ChatWatchStatus.WATCHED, pending > 0)),
                func.count().filter(Chat.watch_status == ChatWatchStatus.WATCHED),
                func.count().filter(Chat.watch_status == ChatWatchStatus.CLEARED),
            ).where(Chat.watch_status.is_not(None), _not_banned(Chat.id))
        )
    ).one()

    offenses = offenses_stmt().subquery()
    offenders = await session.scalar(select(func.count(func.distinct(offenses.c.created_by))))
    suspicious = await session.scalar(
        select(func.count()).select_from(_suspicious_users_stmt(await get_name_patterns(session)).subquery())
    )
    summary = Summary(
        pending=queue_row[0],
        watched=queue_row[1],
        cleared=queue_row[2],
        offenders=offenders or 0,
        suspicious_users=suspicious or 0,
    )
    await _store_json(WATCH_SUMMARY_CACHE_KEY, summary.__dict__)
    return summary


async def _watch_actors(
    session: AsyncSession, chat_ids: list[int]
) -> dict[int, list[tuple[str, datetime, str | None]]]:
    """Записи аудита о смене наблюдения: chat_id -> [(новый статус, когда, кто)], новые первыми."""
    if not chat_ids:
        return {}
    stmt = (
        select(SettingsAuditLog, User.username, User.first_name)
        .outerjoin(User, User.id == SettingsAuditLog.user_id)
        .where(
            SettingsAuditLog.chat_id.in_(chat_ids),
            SettingsAuditLog.changes.contains([{"field": "watch_status"}]),
        )
        .order_by(SettingsAuditLog.created_at.desc(), SettingsAuditLog.id.desc())
    )
    result: dict[int, list[tuple[str, datetime, str | None]]] = defaultdict(list)
    for audit, username, first_name in (await session.execute(stmt)).all():
        status = next((c.get("new") for c in audit.changes if c.get("field") == "watch_status"), None)
        result[audit.chat_id].append((status, audit.created_at, actor_label(audit.user_id, username, first_name)))
    return result


async def get_queue(
    session: AsyncSession, queue_filter: QueueFilter, page: int, limit: int
) -> tuple[list[QueueItem], int]:
    """Чаты очереди: больше ждущих решения — выше, затем недавно поставленные."""
    conditions = _queue_conditions(queue_filter)
    total = await session.scalar(select(func.count(Chat.id)).where(*conditions)) or 0

    pending = _pending_count().label("pending")
    stmt = (
        select(
            Chat,
            _trigger_count().label("total"),
            _trigger_count(Trigger.created_at >= Chat.watched_at).label("fresh"),
            pending,
        )
        .where(*conditions)
        .order_by(pending.desc(), Chat.watched_at.desc().nullslast(), Chat.id.desc())
        .offset((page - 1) * limit)
        .limit(limit)
    )
    rows = (await session.execute(stmt)).all()
    actors = await _watch_actors(session, [chat.id for chat, *_ in rows])

    items = []
    for chat, total_triggers, fresh, pending_triggers in rows:
        item = QueueItem(
            chat_id=chat.id,
            title=chat.title,
            username=chat.username,
            photo_id=chat.photo_id,
            watch_status=chat.watch_status,
            watch_reason=chat.watch_reason,
            watched_at=chat.watched_at,
            triggers_total=total_triggers,
            triggers_new=fresh if chat.watched_at is not None else 0,
            triggers_pending=pending_triggers,
        )
        history = actors.get(chat.id, [])
        # Ручная постановка пишет аудит в той же транзакции, что и watched_at
        watched = next((h for h in history if h[0] == ChatWatchStatus.WATCHED), None)
        if watched is not None and chat.watched_at is not None and watched[1] >= chat.watched_at:
            item.watched_by = watched[2]
        cleared = next((h for h in history if h[0] == ChatWatchStatus.CLEARED), None)
        if chat.watch_status == ChatWatchStatus.CLEARED and cleared is not None:
            item.cleared_at, item.cleared_by = cleared[1], cleared[2]
        items.append(item)
    return items, total


# ── рецидивисты ──────────────────────────────────────────────────────────────


@dataclass
class ChatRef:
    chat_id: int
    title: str | None
    photo_id: str | None = None
    watch_status: str | None = None
    is_banned: bool = False
    triggers: int = 0
    is_member: bool = False


@dataclass
class Offender:
    user_id: int
    first_name: str | None
    last_name: str | None
    username: str | None
    banned_chats: list[ChatRef] = field(default_factory=list)
    active_chats: list[ChatRef] = field(default_factory=list)

    @property
    def watchable_chats(self) -> int:
        return sum(1 for c in self.active_chats if c.watch_status is None)


def _active_chats_stmt(user_ids: list[int]) -> Select:
    """Незабаненные чаты, где у авторов есть неудалённые триггеры, с их числом."""
    return (
        select(
            Trigger.created_by,
            Chat.id,
            Chat.title,
            Chat.photo_id,
            Chat.watch_status,
            func.count(Trigger.id),
        )
        .join(Chat, Chat.id == Trigger.chat_id)
        .where(Trigger.created_by.in_(user_ids), Trigger.is_deleted.is_(False), _not_banned(Trigger.chat_id))
        .group_by(Trigger.created_by, Chat.id)
        .order_by(func.count(Trigger.id).desc(), Chat.id)
    )


async def get_offenders(session: AsyncSession, page: int, limit: int) -> tuple[list[Offender], int]:
    """Рецидивисты (по offenses_stmt): недавние нарушения — выше."""
    offenses = offenses_stmt().add_columns(Trigger.id.label("trigger_id")).subquery()
    total = await session.scalar(select(func.count(func.distinct(offenses.c.created_by)))) or 0
    page_stmt = (
        select(offenses.c.created_by)
        .group_by(offenses.c.created_by)
        .order_by(func.max(offenses.c.trigger_id).desc(), offenses.c.created_by)
        .offset((page - 1) * limit)
        .limit(limit)
    )
    user_ids = list((await session.execute(page_stmt)).scalars().all())
    if not user_ids:
        return [], total

    users = {u.id: u for u in (await session.execute(select(User).where(User.id.in_(user_ids)))).scalars().all()}
    result = {
        uid: Offender(
            user_id=uid,
            first_name=users[uid].first_name if uid in users else None,
            last_name=users[uid].last_name if uid in users else None,
            username=users[uid].username if uid in users else None,
        )
        for uid in user_ids
    }

    banned_stmt = (
        select(offenses.c.created_by, offenses.c.chat_id, offenses.c.title)
        .where(offenses.c.created_by.in_(user_ids))
        .distinct()
        .order_by(offenses.c.created_by, offenses.c.chat_id)
    )
    for uid, chat_id, title in (await session.execute(banned_stmt)).all():
        result[uid].banned_chats.append(ChatRef(chat_id=chat_id, title=title, is_banned=True))

    for uid, chat_id, title, photo_id, status, count in (await session.execute(_active_chats_stmt(user_ids))).all():
        result[uid].active_chats.append(
            ChatRef(chat_id=chat_id, title=title, photo_id=photo_id, watch_status=status, triggers=count)
        )
    return [result[uid] for uid in user_ids], total


async def watch_offender_chats(session: AsyncSession, user_id: int, admin: User) -> list[int] | None:
    """Поставить вручную все чаты рецидивиста без наблюдения. None — он не рецидивист."""
    offense = await find_offense(session, user_id)
    if offense is None:
        return None
    user = await session.get(User, user_id)
    admin_name = actor_label(admin.id, admin.username, admin.first_name)
    reason = f"{offense_reason(user, user_id, *offense)}; поставлен вручную ({admin_name})"

    rows = (await session.execute(_active_chats_stmt([user_id]))).all()
    targets = [chat_id for _, chat_id, _, _, status, _ in rows if status is None]
    return [chat_id for chat_id in targets if await watch_chat(session, chat_id, reason, actor_id=admin.id)]


# ── подозрительные имена ─────────────────────────────────────────────────────


@dataclass
class SuspiciousUser:
    user_id: int
    first_name: str | None
    last_name: str | None
    username: str | None
    pattern: str | None
    chats: list[ChatRef] = field(default_factory=list)
    chats_total: int = 0


def _suspicious_users_stmt(patterns: tuple[str, ...] | list[str]) -> Select:
    return select(User).where(User.id.not_in(TELEGRAM_SERVICE_USER_IDS), suspicious_name_clause(patterns))


async def get_suspicious_users(session: AsyncSession, page: int, limit: int) -> tuple[list[SuspiciousUser], int]:
    """Пользователи с подозрительным именем и их чаты: авторские и только по участию."""
    patterns = await get_name_patterns(session)
    base = _suspicious_users_stmt(patterns)
    total = await session.scalar(select(func.count()).select_from(base.subquery())) or 0
    stmt = base.order_by(User.created_at.desc(), User.id.desc()).offset((page - 1) * limit).limit(limit)
    users = list((await session.execute(stmt)).scalars().all())
    if not users:
        return [], total
    user_ids = [u.id for u in users]

    triggers: dict[tuple[int, int], int] = {}
    trigger_stmt = (
        select(Trigger.created_by, Trigger.chat_id, func.count(Trigger.id))
        .where(Trigger.created_by.in_(user_ids), Trigger.is_deleted.is_(False))
        .group_by(Trigger.created_by, Trigger.chat_id)
    )
    for uid, chat_id, count in (await session.execute(trigger_stmt)).all():
        triggers[(uid, chat_id)] = count
    members = set(
        (await session.execute(select(UserChat.user_id, UserChat.chat_id).where(UserChat.user_id.in_(user_ids)))).all()
    )

    chat_ids = {chat_id for _, chat_id in triggers} | {chat_id for _, chat_id in members}
    chats: dict[int, tuple] = {}
    if chat_ids:
        chat_stmt = select(Chat.id, Chat.title, Chat.photo_id, Chat.watch_status, _is_banned(Chat.id)).where(
            Chat.id.in_(chat_ids)
        )
        chats = {row[0]: row for row in (await session.execute(chat_stmt)).all()}

    user_patterns = await patterns_for_users(session, user_ids, patterns)
    items = []
    for user in users:
        refs = []
        for chat_id in {c for u, c in triggers if u == user.id} | {c for u, c in members if u == user.id}:
            if chat_id not in chats:
                continue
            _, title, photo_id, status, is_banned = chats[chat_id]
            refs.append(
                ChatRef(
                    chat_id=chat_id,
                    title=title,
                    photo_id=photo_id,
                    watch_status=status,
                    is_banned=bool(is_banned),
                    triggers=triggers.get((user.id, chat_id), 0),
                    is_member=(user.id, chat_id) in members,
                )
            )
        refs.sort(key=lambda r: (-r.triggers, r.chat_id))
        items.append(
            SuspiciousUser(
                user_id=user.id,
                first_name=user.first_name,
                last_name=user.last_name,
                username=user.username,
                pattern=user_patterns.get(user.id),
                chats=refs[:USER_CHATS_LIMIT],
                chats_total=len(refs),
            )
        )
    return items, total


# ── предпросмотр шаблона ─────────────────────────────────────────────────────


@dataclass
class PatternPreview:
    matched_users: int
    samples: list[User]
    new_chats: int


async def ensure_pattern_not_too_broad(session: AsyncSession, pattern: str) -> None:
    """Не дать черновику вида «.» перебрать всю базу в предпросмотре или прогоне."""
    clause = suspicious_name_clause([pattern])
    candidate_users = User.id.not_in(TELEGRAM_SERVICE_USER_IDS)
    matched = await session.scalar(select(func.count(User.id)).where(candidate_users, clause)) or 0
    total = await session.scalar(select(func.count(User.id)).where(candidate_users)) or 0
    if not matched:
        return
    share_limit = int(total * settings.WATCH_PREVIEW_MAX_SHARE) if total >= BROAD_PATTERN_MIN_TOTAL else 0
    limit = min(settings.WATCH_PREVIEW_MAX_USERS, max(share_limit, BROAD_PATTERN_MIN_TOTAL))
    if matched > limit:
        percent = round(matched * 100 / total) if total else 100
        raise PatternError(
            f"Шаблон слишком широкий: подходит под {matched} пользователей ({percent}%). "
            f"Уточните его — допустимо не более {limit}."
        )


async def preview_pattern(session: AsyncSession, pattern: str) -> PatternPreview:
    """Сколько людей совпадёт с шаблоном и сколько чатов встанет под наблюдение."""
    base = _suspicious_users_stmt([pattern])
    matched = await session.scalar(select(func.count()).select_from(base.subquery())) or 0
    samples = list((await session.execute(base.order_by(User.id).limit(PREVIEW_SAMPLES))).scalars().all())
    new_chats_stmt = (
        select(func.count(func.distinct(Trigger.chat_id)))
        .join(Chat, Chat.id == Trigger.chat_id)
        .join(User, User.id == Trigger.created_by)
        .where(
            Trigger.is_deleted.is_(False),
            Chat.watch_status.is_(None),
            _not_banned(Trigger.chat_id),
            User.id.not_in(TELEGRAM_SERVICE_USER_IDS),
            suspicious_name_clause([pattern]),
        )
    )
    new_chats = await session.scalar(new_chats_stmt) or 0
    return PatternPreview(matched_users=matched, samples=samples, new_chats=new_chats)


async def dry_run(session: AsyncSession, draft: str | None) -> list[Candidate]:
    """Пробный прогон backfill по включённым шаблонам и черновику."""
    patterns = await get_name_patterns(session)
    if draft:
        patterns = (*patterns, draft)
    return await collect_candidates(session, patterns)


# ── backfill в фоне ──────────────────────────────────────────────────────────


async def get_backfill_progress() -> dict:
    progress = await valkey.hgetall(BACKFILL_PROGRESS_KEY)
    if not progress:
        return {"status": "idle", "total": 0, "processed": 0, "watched": 0}
    status = progress.get("status", "running")
    if status == "running" and not await valkey.exists(BACKFILL_LOCK_KEY):
        # Замок истёк без завершения: процесс API перезапустили посреди прогона
        status = "interrupted"
    return {
        "status": status,
        "total": int(progress.get("total", 0)),
        "processed": int(progress.get("processed", 0)),
        "watched": int(progress.get("watched", 0)),
        "started_by": progress.get("started_by"),
        "started_at": progress.get("started_at"),
        "finished_at": progress.get("finished_at"),
    }


async def _run_backfill(actor: str) -> None:
    try:
        async with _session_factory() as session:
            candidates = await collect_candidates(session)
            await valkey.hset(BACKFILL_PROGRESS_KEY, mapping={"status": "running", "total": len(candidates)})
            # Подсчёт кандидатов мог занять минуты — продлеваем замок перед циклом
            await valkey.expire(BACKFILL_LOCK_KEY, BACKFILL_LOCK_TTL_SECONDS)
            await valkey.expire(BACKFILL_PROGRESS_KEY, BACKFILL_TTL_SECONDS)

            async def on_step(watched: bool) -> None:
                await valkey.hincrby(BACKFILL_PROGRESS_KEY, "processed", 1)
                if watched:
                    await valkey.hincrby(BACKFILL_PROGRESS_KEY, "watched", 1)
                await valkey.expire(BACKFILL_PROGRESS_KEY, BACKFILL_TTL_SECONDS)
                await valkey.expire(BACKFILL_LOCK_KEY, BACKFILL_LOCK_TTL_SECONDS)

            watched = await apply_candidates(session, candidates, delay=BACKFILL_DELAY_SECONDS, on_step=on_step)
        logger.info("watch backfill by %s: %d of %d chats watched", actor, len(watched), len(candidates))
        status = "completed"
    except Exception:
        logger.exception("Watch backfill failed")
        status = "failed"
    try:
        await valkey.hset(
            BACKFILL_PROGRESS_KEY, mapping={"status": status, "finished_at": datetime.now(UTC).isoformat()}
        )
        await valkey.delete(BACKFILL_LOCK_KEY)
    except Exception:
        logger.exception("Failed to store watch backfill result")


async def start_backfill(actor: str) -> bool:
    """Запустить backfill в фоне. False — уже идёт другой запуск."""
    if not await valkey.set(BACKFILL_LOCK_KEY, actor, nx=True, ex=BACKFILL_LOCK_TTL_SECONDS):
        return False
    await valkey.delete(BACKFILL_PROGRESS_KEY)
    await valkey.hset(
        BACKFILL_PROGRESS_KEY,
        mapping={
            "status": "running",
            "total": 0,
            "processed": 0,
            "watched": 0,
            "started_by": actor,
            "started_at": datetime.now(UTC).isoformat(),
        },
    )
    await valkey.expire(BACKFILL_PROGRESS_KEY, BACKFILL_TTL_SECONDS)
    task = asyncio.create_task(_run_backfill(actor))
    background_tasks.add(task)
    task.add_done_callback(background_tasks.discard)
    return True
