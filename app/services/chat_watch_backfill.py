"""Разовая постановка на наблюдение по уже накопленным данным.

Запуск в контейнере приложения:

    python -m app.services.chat_watch_backfill --dry-run   # только показать
    python -m app.services.chat_watch_backfill             # поставить и разослать карточки

Проверяются оба сигнала (подозрительное имя, автор-рецидивист) по авторам
неудалённых триггеров в незабаненных чатах, которые ещё не под наблюдением и
не сняты с него модератором.
"""

import argparse
import asyncio
import logging
import sys
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TextIO

from sqlalchemy import exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.bot.instance import bot
from app.core.database import engine
from app.db.models.chat import BannedChat, Chat
from app.db.models.trigger import Trigger
from app.db.models.user import User
from app.services.chat_watch_service import (
    TELEGRAM_SERVICE_USER_IDS,
    get_name_patterns,
    name_reason,
    offense_reason,
    offenses_stmt,
    suspicious_name_clause,
    watch_chat,
)

logger = logging.getLogger(__name__)

# Telegram пускает в одну группу/канал не больше ~20 сообщений в минуту
DEFAULT_DELAY_SECONDS = 4.0


@dataclass
class Candidate:
    chat_id: int
    title: str | None
    triggers: int
    reason: str


def _eligible_triggers() -> list:
    """Неудалённые триггеры в незабаненных чатах без состояния наблюдения."""
    return [
        Trigger.is_deleted.is_(False),
        Chat.watch_status.is_(None),
        ~exists().where(BannedChat.chat_id == Trigger.chat_id),
    ]


async def collect_candidates(session: AsyncSession, patterns: tuple[str, ...] | None = None) -> list[Candidate]:
    """Чаты, которые надо поставить на наблюдение, с причиной и числом триггеров.

    patterns — шаблоны имён вместо включённых в БД (пробный прогон с черновиком).
    """
    if patterns is None:
        patterns = await get_name_patterns(session)
    reasons: dict[int, str] = {}

    by_name = (
        select(Trigger.chat_id, User)
        .join(Chat, Chat.id == Trigger.chat_id)
        .join(User, User.id == Trigger.created_by)
        .where(*_eligible_triggers(), User.id.not_in(TELEGRAM_SERVICE_USER_IDS), suspicious_name_clause(patterns))
        .order_by(Trigger.chat_id, User.id)
    )
    for chat_id, user in (await session.execute(by_name)).all():
        reasons.setdefault(chat_id, name_reason(user))

    offenses = (await session.execute(offenses_stmt().order_by(Trigger.id.desc()))).all()
    banned_by_author: dict[int, tuple[int, str | None]] = {}
    for author_id, banned_id, banned_title in offenses:
        banned_by_author.setdefault(author_id, (banned_id, banned_title))

    if banned_by_author:
        by_offense = (
            select(Trigger.chat_id, Trigger.created_by)
            .join(Chat, Chat.id == Trigger.chat_id)
            .where(*_eligible_triggers(), Trigger.created_by.in_(banned_by_author))
            .distinct()
            .order_by(Trigger.chat_id, Trigger.created_by)
        )
        for chat_id, author_id in (await session.execute(by_offense)).all():
            if chat_id in reasons:
                continue
            user = await session.get(User, author_id)
            reasons[chat_id] = offense_reason(user, author_id, *banned_by_author[author_id])

    if not reasons:
        return []

    counts = (
        select(Chat.id, Chat.title, func.count(Trigger.id))
        .join(Trigger, (Trigger.chat_id == Chat.id) & Trigger.is_deleted.is_(False))
        .where(Chat.id.in_(reasons))
        .group_by(Chat.id, Chat.title)
        .order_by(Chat.id)
    )
    return [
        Candidate(chat_id=chat_id, title=title, triggers=count, reason=reasons[chat_id])
        for chat_id, title, count in (await session.execute(counts)).all()
    ]


async def apply_candidates(
    session: AsyncSession,
    candidates: list[Candidate],
    *,
    delay: float,
    on_step: Callable[[bool], Awaitable[None]] | None = None,
) -> list[int]:
    """Поставить кандидатов на наблюдение с паузой после каждой карточки.

    on_step(watched) вызывается после каждого кандидата — для прогресса фонового запуска.
    """
    watched: list[int] = []
    for c in candidates:
        done = await watch_chat(session, c.chat_id, c.reason)
        if done:
            watched.append(c.chat_id)
        if on_step is not None:
            await on_step(done)
        if done:
            await asyncio.sleep(delay)
    return watched


async def run(session: AsyncSession, *, dry_run: bool, delay: float, out: TextIO) -> list[int]:
    """Показать (dry_run) или поставить кандидатов на наблюдение. Возвращает id чатов."""
    candidates = await collect_candidates(session)
    for c in candidates:
        print(f"{c.chat_id}\t{c.title or '—'}\tтриггеров: {c.triggers}\t{c.reason}", file=out)

    if dry_run:
        print(f"Dry run: под наблюдение попадут {len(candidates)} чатов, ничего не изменено", file=out)
        return [c.chat_id for c in candidates]

    watched = await apply_candidates(session, candidates, delay=delay)
    print(f"Поставлено на наблюдение: {len(watched)} из {len(candidates)}", file=out)
    return watched


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m app.services.chat_watch_backfill",
        description="Поставить на наблюдение чаты по существующим триггерам",
    )
    parser.add_argument("--dry-run", action="store_true", help="только показать чаты, ничего не менять")
    parser.add_argument(
        "--delay",
        type=float,
        default=DEFAULT_DELAY_SECONDS,
        help=f"пауза между карточками в секундах (по умолчанию {DEFAULT_DELAY_SECONDS})",
    )
    return parser.parse_args(argv)


async def _main(argv: list[str]) -> None:
    args = parse_args(argv)
    try:
        async with async_sessionmaker(engine, expire_on_commit=False)() as session:
            await run(session, dry_run=args.dry_run, delay=args.delay, out=sys.stdout)
    finally:
        await bot.session.close()
        await engine.dispose()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(_main(sys.argv[1:]))
