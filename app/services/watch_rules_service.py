"""Шаблоны подозрительных имён для наблюдения за чатами: проверка и правка."""

from sqlalchemy import ColumnElement, func, literal, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.db.models.user import User
from app.db.models.watch_pattern import WatchNamePattern
from app.services.chat_watch_service import (
    PATTERN_QUERY_TIMEOUT_MS,
    TELEGRAM_SERVICE_USER_IDS,
    invalidate_name_patterns,
    user_name_sql,
)

PATTERN_MAX_LENGTH = 200


class PatternError(ValueError):
    """Шаблон нельзя сохранить; текст ошибки показывается модератору."""


def can_edit_watch_rules(user: User) -> bool:
    """Право менять шаблоны и запускать постановку на наблюдение по базе."""
    return user.id in settings.BOT_ADMINS or bool(user.can_edit_watch_rules)


async def validate_pattern(session: AsyncSession, pattern: str, *, exclude_id: int | None = None) -> str:
    """Проверить шаблон и вернуть его без пробелов по краям; PatternError, если нельзя."""
    pattern = pattern.strip()
    if not pattern:
        raise PatternError("Пустой шаблон")
    if len(pattern) > PATTERN_MAX_LENGTH:
        raise PatternError(f"Шаблон длиннее {PATTERN_MAX_LENGTH} символов")

    # Единственный движок проверки — Postgres: синтаксис и пустое совпадение
    # проверяются тем же ~*, которым шаблон применяется к именам в списках.
    # SAVEPOINT и statement_timeout: плохой шаблон не ломает транзакцию и не держит БД.
    try:
        async with session.begin_nested():
            await session.execute(text(f"SET LOCAL statement_timeout = {PATTERN_QUERY_TIMEOUT_MS}"))
            matches_empty = await session.scalar(select(literal("").op("~*")(pattern)))
    except DBAPIError as e:
        detail = str(e.orig).splitlines()[0] if e.orig is not None else str(e)
        raise PatternError(f"Неверное регулярное выражение (Postgres): {detail}") from None
    if matches_empty:
        raise PatternError("Шаблон подходит под пустую строку, то есть под любое имя")

    duplicate = select(WatchNamePattern.id).where(WatchNamePattern.pattern == pattern)
    if exclude_id is not None:
        duplicate = duplicate.where(WatchNamePattern.id != exclude_id)
    if await session.scalar(duplicate) is not None:
        raise PatternError("Такой шаблон уже есть")
    return pattern


async def list_patterns(session: AsyncSession) -> list[WatchNamePattern]:
    result = await session.execute(select(WatchNamePattern).order_by(WatchNamePattern.id))
    return list(result.scalars().all())


async def create_pattern(
    session: AsyncSession, pattern: str, *, created_by: int | None, is_enabled: bool = True
) -> WatchNamePattern:
    pattern = await validate_pattern(session, pattern)
    row = WatchNamePattern(pattern=pattern, is_enabled=is_enabled, created_by=created_by)
    session.add(row)
    await session.commit()
    await session.refresh(row)
    await _invalidate_caches()
    return row


async def _invalidate_caches() -> None:
    """Сбросить кэш шаблонов и счётчиков страницы наблюдения."""
    invalidate_name_patterns()
    # Локальный импорт: watch_admin_service импортирует этот модуль для подсчёта совпадений
    from app.services.watch_admin_service import invalidate_watch_cache

    await invalidate_watch_cache()


async def update_pattern(
    session: AsyncSession, pattern_id: int, *, pattern: str | None = None, is_enabled: bool | None = None
) -> WatchNamePattern | None:
    row = await session.get(WatchNamePattern, pattern_id)
    if row is None:
        return None
    if pattern is not None:
        row.pattern = await validate_pattern(session, pattern, exclude_id=pattern_id)
    if is_enabled is not None:
        row.is_enabled = is_enabled
    await session.commit()
    await session.refresh(row)
    await _invalidate_caches()
    return row


async def delete_pattern(session: AsyncSession, pattern_id: int) -> bool:
    row = await session.get(WatchNamePattern, pattern_id)
    if row is None:
        return False
    await session.delete(row)
    await session.commit()
    await _invalidate_caches()
    return True


def _candidate_users() -> ColumnElement[bool]:
    return User.id.not_in(TELEGRAM_SERVICE_USER_IDS)


async def pattern_user_counts(session: AsyncSession, patterns: list[str]) -> list[int]:
    """Сколько пользователей совпадает с каждым шаблоном — одним запросом."""
    if not patterns:
        return []
    text = user_name_sql()
    columns = [func.count().filter(text.op("~*")(p)) for p in patterns]
    row = (await session.execute(select(*columns).where(_candidate_users()))).one()
    return [int(v) for v in row]
