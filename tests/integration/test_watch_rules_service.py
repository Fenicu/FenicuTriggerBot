"""Шаблоны подозрительных имён в БД: кэш, валидация, CRUD, право на правку."""

import pytest
from app.core.config import settings
from app.db.models.watch_pattern import WatchNamePattern
from app.services import chat_watch_service, watch_rules_service
from app.services.chat_watch_service import DEFAULT_NAME_PATTERNS
from app.services.watch_rules_service import PatternError
from sqlalchemy import select, update

from tests.factories import create_user


async def test_defaults_are_seeded_and_enabled(db_session):
    patterns = await chat_watch_service.get_name_patterns(db_session)
    assert patterns == DEFAULT_NAME_PATTERNS


async def test_disabled_patterns_are_not_used(db_session):
    await db_session.execute(
        update(WatchNamePattern).where(WatchNamePattern.pattern == "кладмен").values(is_enabled=False)
    )
    await db_session.commit()

    patterns = await chat_watch_service.get_name_patterns(db_session)
    assert "кладмен" not in patterns
    assert len(patterns) == 2


async def test_patterns_are_cached_until_invalidated(db_session):
    assert "кладмен" in await chat_watch_service.get_name_patterns(db_session)
    await db_session.execute(update(WatchNamePattern).values(is_enabled=False))
    await db_session.commit()

    assert "кладмен" in await chat_watch_service.get_name_patterns(db_session)
    chat_watch_service.invalidate_name_patterns()
    assert await chat_watch_service.get_name_patterns(db_session) == ()


async def test_pattern_cache_expires(db_session, monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(chat_watch_service.time, "monotonic", lambda: now[0])
    await chat_watch_service.get_name_patterns(db_session)
    await db_session.execute(update(WatchNamePattern).values(is_enabled=False))
    await db_session.commit()

    now[0] += chat_watch_service.NAME_PATTERNS_CACHE_TTL + 1
    assert await chat_watch_service.get_name_patterns(db_session) == ()


async def test_author_watch_reason_uses_db_patterns(db_session):
    author = await create_user(db_session, first_name="Продам гараж")
    await db_session.commit()
    assert await chat_watch_service.author_watch_reason(db_session, author.id) is None

    await watch_rules_service.create_pattern(db_session, "продам", created_by=None)

    reason = await chat_watch_service.author_watch_reason(db_session, author.id)
    assert reason is not None
    assert "Продам гараж" in reason


# ── валидация ────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("pattern", "message"),
    [
        ("(ищу", "регулярное выражение"),
        ("(?P<name>ищу)", "Postgres"),
        ("ищу|", "пустую строку"),
        ("a*", "пустую строку"),
        ("x" * 201, "200"),
        ("   ", "Пустой"),
        ("кладмен", "уже есть"),
    ],
)
async def test_validate_rejects_bad_patterns(db_session, pattern, message):
    with pytest.raises(PatternError) as exc:
        await watch_rules_service.validate_pattern(db_session, pattern)
    assert message in str(exc.value)


async def test_validate_keeps_session_usable_after_postgres_error(db_session):
    with pytest.raises(PatternError):
        await watch_rules_service.validate_pattern(db_session, "(?P<name>ищу)")
    assert await watch_rules_service.validate_pattern(db_session, "  ищу\\s*дроп ") == "ищу\\s*дроп"


async def test_validate_allows_own_pattern_on_update(db_session):
    row = await db_session.scalar(select(WatchNamePattern).where(WatchNamePattern.pattern == "кладмен"))
    assert await watch_rules_service.validate_pattern(db_session, "кладмен", exclude_id=row.id) == "кладмен"


# ── CRUD ─────────────────────────────────────────────────────────────────────


async def test_create_update_delete_invalidate_cache(db_session):
    await chat_watch_service.get_name_patterns(db_session)

    created = await watch_rules_service.create_pattern(db_session, "дроп", created_by=42)
    assert created.created_by == 42
    assert "дроп" in await chat_watch_service.get_name_patterns(db_session)

    await watch_rules_service.update_pattern(db_session, created.id, is_enabled=False)
    assert "дроп" not in await chat_watch_service.get_name_patterns(db_session)

    await watch_rules_service.update_pattern(db_session, created.id, pattern="дропы", is_enabled=True)
    assert "дропы" in await chat_watch_service.get_name_patterns(db_session)

    assert await watch_rules_service.delete_pattern(db_session, created.id) is True
    assert "дропы" not in await chat_watch_service.get_name_patterns(db_session)
    assert await watch_rules_service.delete_pattern(db_session, created.id) is False


async def test_update_validates_new_text(db_session):
    created = await watch_rules_service.create_pattern(db_session, "дроп", created_by=None)
    with pytest.raises(PatternError):
        await watch_rules_service.update_pattern(db_session, created.id, pattern="кладмен")
    assert await watch_rules_service.update_pattern(db_session, 10**9, is_enabled=False) is None


async def test_pattern_user_counts_one_per_pattern(db_session):
    await create_user(db_session, first_name="Ищу курьера")
    await create_user(db_session, first_name="Кладмен", last_name="ищу курьера")
    await create_user(db_session, id=777000, first_name="кладмен")
    await create_user(db_session, first_name="Иван")
    await db_session.commit()

    counts = await watch_rules_service.pattern_user_counts(db_session, ["кладмен", "ищу\\s*курьер", "продам"])
    assert counts == [1, 2, 0]
    assert await watch_rules_service.pattern_user_counts(db_session, []) == []


# ── право на правку ──────────────────────────────────────────────────────────


async def test_can_edit_watch_rules(db_session, monkeypatch):
    plain = await create_user(db_session, is_bot_moderator=True)
    granted = await create_user(db_session, is_bot_moderator=True, can_edit_watch_rules=True)
    admin = await create_user(db_session)
    monkeypatch.setattr(settings, "BOT_ADMINS_STR", str(admin.id))

    assert watch_rules_service.can_edit_watch_rules(plain) is False
    assert watch_rules_service.can_edit_watch_rules(granted) is True
    assert watch_rules_service.can_edit_watch_rules(admin) is True
