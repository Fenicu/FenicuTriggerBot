"""Интеграционные тесты app/services/chat_watch_service.py."""

from unittest.mock import AsyncMock

import pytest
from app.db.models.chat import Chat, ChatWatchStatus
from app.db.models.moderation_history import ModerationHistory, ModerationStep
from app.db.models.settings_audit import SettingsAuditLog
from app.db.models.trigger import ModerationStatus
from app.db.models.user import User
from app.services import chat_trust_service, chat_watch_service, watch_rules_service
from app.services.chat_watch_service import DEFAULT_NAME_PATTERNS, WATCH_CATEGORY
from sqlalchemy import select

from tests.factories import create_banned_chat, create_chat, create_trigger, create_user


@pytest.fixture(autouse=True)
def mock_bots(monkeypatch):
    """Ни одно уведомление не уходит в настоящий Telegram."""
    trust_bot = AsyncMock()
    monkeypatch.setattr(chat_trust_service, "bot", trust_bot)
    card = AsyncMock()
    monkeypatch.setattr(chat_watch_service, "publish_chat_watch_card", card)
    return card


async def _reload(session, chat_id: int) -> Chat:
    chat = await session.get(Chat, chat_id)
    await session.refresh(chat)
    return chat


# ── сигнал «повторный нарушитель» ─────────────────────────────────────────────


async def test_offense_flagged_trigger_in_banned_chat_counts_even_if_deleted(db_session):
    author = await create_user(db_session)
    banned = await create_chat(db_session, title="Shop")
    await create_trigger(
        db_session,
        banned.id,
        author.id,
        moderation_status=ModerationStatus.FLAGGED,
        moderation_reason="Drugs: ad",
        is_deleted=True,
    )
    await create_banned_chat(db_session, banned.id, reason="Нарк")
    await db_session.commit()

    offense = await chat_watch_service.find_offense(db_session, author.id)
    assert offense == (banned.id, "Shop")


async def test_offense_ignores_ai_error_and_unbanned_chats(db_session):
    author = await create_user(db_session)
    banned = await create_chat(db_session)
    other = await create_chat(db_session)
    await create_trigger(
        db_session, banned.id, author.id, moderation_status=ModerationStatus.FLAGGED, moderation_reason="AI Error"
    )
    await create_trigger(db_session, banned.id, author.id, moderation_status=ModerationStatus.SAFE)
    await create_trigger(
        db_session, other.id, author.id, moderation_status=ModerationStatus.FLAGGED, moderation_reason="Scam: x"
    )
    await create_banned_chat(db_session, banned.id)
    await db_session.commit()

    assert await chat_watch_service.find_offense(db_session, author.id) is None


async def test_offense_trigger_referenced_by_card_ban(db_session):
    """Бан из карточки модерации считает автора нарушителем даже для AI Error."""
    author = await create_user(db_session)
    banned = await create_chat(db_session)
    trigger = await create_trigger(
        db_session,
        banned.id,
        author.id,
        moderation_status=ModerationStatus.FLAGGED,
        moderation_reason="AI Error",
        is_deleted=True,
    )
    await create_banned_chat(db_session, banned.id, reason=f"Banned via moderation trigger {trigger.id} by mod")
    await db_session.commit()

    assert await chat_watch_service.find_offense(db_session, author.id) == (banned.id, banned.title)


async def test_offense_ignores_watch_flagged_trigger_in_banned_chat(db_session):
    """Watch-флаг — правильный Safe-вердикт наблюдаемого чата, автор не нарушитель."""
    author = await create_user(db_session)
    banned = await create_chat(db_session)
    await create_trigger(
        db_session,
        banned.id,
        author.id,
        moderation_status=ModerationStatus.FLAGGED,
        moderation_reason="Safe verdict of watched chat",
        moderation_category=WATCH_CATEGORY,
    )
    await create_banned_chat(db_session, banned.id)
    await db_session.commit()

    assert await chat_watch_service.find_offense(db_session, author.id) is None


async def test_offense_still_counts_model_flagged_author(db_session):
    author = await create_user(db_session)
    banned = await create_chat(db_session)
    await create_trigger(
        db_session,
        banned.id,
        author.id,
        moderation_status=ModerationStatus.FLAGGED,
        moderation_reason="Drugs: ad",
        moderation_category="Drugs",
    )
    await create_banned_chat(db_session, banned.id)
    await db_session.commit()

    assert await chat_watch_service.find_offense(db_session, author.id) == (banned.id, banned.title)


async def test_long_number_in_ban_reason_does_not_break_offense_queries(db_session):
    author = await create_user(db_session)
    banned = await create_chat(db_session)
    await create_trigger(db_session, banned.id, author.id, moderation_status=ModerationStatus.SAFE)
    await create_banned_chat(db_session, banned.id, reason="moderation trigger 99999999999")
    await db_session.commit()

    assert await chat_watch_service.find_offense(db_session, author.id) is None


async def test_offense_trigger_with_manual_banned_history(db_session):
    author = await create_user(db_session)
    banned = await create_chat(db_session)
    trigger = await create_trigger(db_session, banned.id, author.id, moderation_status=ModerationStatus.ERROR)
    db_session.add(ModerationHistory(trigger_id=trigger.id, step=ModerationStep.MANUAL_BANNED))
    await create_banned_chat(db_session, banned.id, reason="manual")
    await db_session.commit()

    assert await chat_watch_service.find_offense(db_session, author.id) == (banned.id, banned.title)


# ── watch_chat / clear_watch ─────────────────────────────────────────────────


async def test_watch_chat_sets_state_revokes_auto_trust_and_posts_card(db_session, mock_bots):
    chat = await create_chat(db_session, is_trusted=True, trust_auto_granted=True)
    await db_session.commit()

    assert await chat_watch_service.watch_chat(db_session, chat.id, "причина") is True

    chat = await _reload(db_session, chat.id)
    assert chat.watch_status == ChatWatchStatus.WATCHED
    assert chat.watch_reason == "причина"
    assert chat.watched_at is not None
    assert chat.is_trusted is False
    mock_bots.assert_awaited_once_with(chat.id)


async def test_watch_chat_keeps_manual_trust(db_session):
    chat = await create_chat(db_session, is_trusted=True, trust_auto_granted=False)
    await db_session.commit()

    await chat_watch_service.watch_chat(db_session, chat.id, "причина")

    chat = await _reload(db_session, chat.id)
    assert chat.is_trusted is True


async def test_watch_chat_twice_posts_one_card(db_session, mock_bots):
    chat = await create_chat(db_session)
    await db_session.commit()

    assert await chat_watch_service.watch_chat(db_session, chat.id, "первая") is True
    assert await chat_watch_service.watch_chat(db_session, chat.id, "вторая") is False

    chat = await _reload(db_session, chat.id)
    assert chat.watch_reason == "первая"
    mock_bots.assert_awaited_once()


async def test_auto_watch_skips_cleared_and_banned_chats(db_session, mock_bots):
    cleared = await create_chat(db_session, watch_status=ChatWatchStatus.CLEARED)
    banned = await create_chat(db_session)
    await create_banned_chat(db_session, banned.id)
    await db_session.commit()

    assert await chat_watch_service.watch_chat(db_session, cleared.id, "auto") is False
    assert await chat_watch_service.watch_chat(db_session, banned.id, "auto") is False
    mock_bots.assert_not_awaited()


async def test_manual_watch_of_cleared_chat_is_allowed_and_audited(db_session):
    moderator_id = (await create_user(db_session)).id
    chat = await create_chat(db_session, watch_status=ChatWatchStatus.CLEARED)
    await db_session.commit()

    assert await chat_watch_service.watch_chat(db_session, chat.id, "вручную", actor_id=moderator_id) is True

    chat = await _reload(db_session, chat.id)
    assert chat.watch_status == ChatWatchStatus.WATCHED
    entries = (await db_session.execute(select(SettingsAuditLog))).scalars().all()
    assert len(entries) == 1
    assert entries[0].user_id == moderator_id
    assert entries[0].changes[0]["field"] == "watch_status"
    assert entries[0].changes[0]["new"] == "watched"


async def test_clear_watch_does_nothing_for_never_watched_chat(db_session, monkeypatch):
    publish = AsyncMock()
    monkeypatch.setattr(chat_watch_service, "publish_card_update", publish)
    chat = await create_chat(db_session)
    await db_session.commit()

    assert await chat_watch_service.clear_watch(db_session, chat.id) is False

    chat = await _reload(db_session, chat.id)
    assert chat.watch_status is None
    publish.assert_not_awaited()


async def test_clear_watch_sets_cleared_and_blocks_auto_watch(db_session):
    moderator = await create_user(db_session)
    chat = await create_chat(db_session)
    await db_session.commit()
    await chat_watch_service.watch_chat(db_session, chat.id, "auto")

    assert await chat_watch_service.clear_watch(db_session, chat.id, actor_id=moderator.id) is True
    assert await chat_watch_service.clear_watch(db_session, chat.id, actor_id=moderator.id) is False
    assert await chat_watch_service.watch_chat(db_session, chat.id, "auto again") is False

    chat = await _reload(db_session, chat.id)
    assert chat.watch_status == ChatWatchStatus.CLEARED


# ── ensure_watch_for_author ──────────────────────────────────────────────────


async def test_suspicious_author_puts_chat_under_watch(db_session):
    author = await create_user(db_session, first_name="Ищу", last_name="курьера", username="shop")
    chat = await create_chat(db_session)
    await db_session.commit()

    assert await chat_watch_service.ensure_watch_for_author(db_session, chat.id, author.id) is True

    chat = await _reload(db_session, chat.id)
    assert chat.watch_status == ChatWatchStatus.WATCHED
    assert "Ищу курьера @shop" in chat.watch_reason
    assert str(author.id) in chat.watch_reason


async def test_repeat_offender_puts_chat_under_watch(db_session):
    author = await create_user(db_session)
    banned = await create_chat(db_session, title="AtLas")
    await create_trigger(
        db_session, banned.id, author.id, moderation_status=ModerationStatus.FLAGGED, moderation_reason="Drugs: x"
    )
    await create_banned_chat(db_session, banned.id)
    chat = await create_chat(db_session, title="AtLas RezerV 1")
    await db_session.commit()

    assert await chat_watch_service.ensure_watch_for_author(db_session, chat.id, author.id) is True

    chat = await _reload(db_session, chat.id)
    assert "AtLas" in chat.watch_reason
    assert str(banned.id) in chat.watch_reason


async def test_ordinary_author_does_not_watch(db_session, mock_bots):
    author = await create_user(db_session)
    chat = await create_chat(db_session)
    await db_session.commit()

    assert await chat_watch_service.ensure_watch_for_author(db_session, chat.id, author.id) is False
    chat = await _reload(db_session, chat.id)
    assert chat.watch_status is None
    mock_bots.assert_not_awaited()


async def test_ensure_watch_reports_already_watched_chat(db_session):
    author = await create_user(db_session)
    chat = await create_chat(db_session, watch_status=ChatWatchStatus.WATCHED, watch_reason="r")
    await db_session.commit()

    assert await chat_watch_service.ensure_watch_for_author(db_session, chat.id, author.id) is True


async def test_suspicious_author_does_not_watch_cleared_chat(db_session):
    author = await create_user(db_session, first_name="Кладмен")
    chat = await create_chat(db_session, watch_status=ChatWatchStatus.CLEARED)
    await db_session.commit()

    assert await chat_watch_service.ensure_watch_for_author(db_session, chat.id, author.id) is False


@pytest.mark.parametrize("service_id", [1087968824, 136817688, 777000])
async def test_service_identity_gives_no_signal(db_session, mock_bots, service_id):
    """Ни имя, ни отмеченные триггеры в бане у служебной личности не считаются сигналом."""
    await create_user(db_session, id=service_id, first_name="Ищу курьера")
    banned = await create_chat(db_session)
    await create_trigger(
        db_session, banned.id, service_id, moderation_status=ModerationStatus.FLAGGED, moderation_reason="Drugs: x"
    )
    await create_banned_chat(db_session, banned.id)
    chat = await create_chat(db_session)
    await db_session.commit()

    assert await chat_watch_service.find_offense(db_session, service_id) is None
    assert await chat_watch_service.author_watch_reason(db_session, service_id) is None
    assert await chat_watch_service.ensure_watch_for_author(db_session, chat.id, service_id) is False
    chat = await _reload(db_session, chat.id)
    assert chat.watch_status is None
    mock_bots.assert_not_awaited()


# ── распространение наблюдения при бане ──────────────────────────────────────


async def test_ban_propagation_watches_other_chats_of_offenders(db_session, mock_bots):
    offender = await create_user(db_session, first_name="Shop")
    bystander = await create_user(db_session)
    banned = await create_chat(db_session, title="Shop main")
    reserve = await create_chat(db_session, title="Reserve")
    only_deleted = await create_chat(db_session)
    cleared = await create_chat(db_session, watch_status=ChatWatchStatus.CLEARED)
    other_banned = await create_chat(db_session)
    bystander_chat = await create_chat(db_session)

    await create_trigger(
        db_session, banned.id, offender.id, moderation_status=ModerationStatus.FLAGGED, moderation_reason="Drugs: x"
    )
    await create_trigger(db_session, banned.id, bystander.id)
    await create_trigger(db_session, reserve.id, offender.id)
    await create_trigger(db_session, only_deleted.id, offender.id, is_deleted=True)
    await create_trigger(db_session, cleared.id, offender.id)
    await create_trigger(db_session, other_banned.id, offender.id)
    await create_trigger(db_session, bystander_chat.id, bystander.id)
    await create_banned_chat(db_session, other_banned.id)
    await create_banned_chat(db_session, banned.id)
    await db_session.commit()

    watched = await chat_watch_service.watch_chats_of_offenders(db_session, banned.id)

    assert watched == [reserve.id]
    reserve = await _reload(db_session, reserve.id)
    assert reserve.watch_status == ChatWatchStatus.WATCHED
    assert "Shop main" in reserve.watch_reason
    assert str(offender.id) in reserve.watch_reason
    mock_bots.assert_awaited_once_with(reserve.id)


async def test_ban_propagation_ignores_service_identities(db_session, mock_bots):
    """Бан чата с триггером анонимного админа не задевает чужие чаты, настоящий нарушитель задевает."""
    anonymous = await create_user(db_session, id=1087968824)
    offender = await create_user(db_session)
    banned = await create_chat(db_session)
    reserve = await create_chat(db_session)
    unrelated = await create_chat(db_session)
    for author in (anonymous, offender):
        await create_trigger(
            db_session, banned.id, author.id, moderation_status=ModerationStatus.FLAGGED, moderation_reason="Drugs: x"
        )
    await create_trigger(db_session, reserve.id, offender.id)
    await create_trigger(db_session, unrelated.id, anonymous.id)
    await create_banned_chat(db_session, banned.id)
    await db_session.commit()

    watched = await chat_watch_service.watch_chats_of_offenders(db_session, banned.id)

    assert watched == [reserve.id]
    unrelated = await _reload(db_session, unrelated.id)
    assert unrelated.watch_status is None
    mock_bots.assert_awaited_once_with(reserve.id)


async def test_get_watch_reason(db_session):
    watched = await create_chat(db_session, watch_status=ChatWatchStatus.WATCHED, watch_reason="r")
    cleared = await create_chat(db_session, watch_status=ChatWatchStatus.CLEARED, watch_reason="old")
    await db_session.commit()

    assert await chat_watch_service.get_watch_reason(db_session, watched.id) == "r"
    assert await chat_watch_service.get_watch_reason(db_session, cleared.id) is None


async def test_suspicious_name_clause_matches_expected_names(db_session):
    names = [
        ("Ищу курьера", None, None),
        ("ИЩУ", "АДМИНА", None),
        ("Нужны", "курьеры", None),
        ("Работа", "закладки", None),
        ("Иван", "Петров", "ivan"),
        ("Ищу", None, None),
        ("Админ", None, "kladmen_shop"),
    ]
    users = []
    for first, last, username in names:
        users.append(await create_user(db_session, first_name=first, last_name=last, username=username))
    await db_session.commit()

    clause = chat_watch_service.suspicious_name_clause(DEFAULT_NAME_PATTERNS)
    result = await db_session.execute(select(User.id).where(clause))
    sql_ids = set(result.scalars().all())
    assert len(sql_ids) == 4
    assert sql_ids == {u.id for u in users[:4]}


async def test_live_check_and_list_agree(db_session):
    """Живая проверка автора и список используют одно SQL-условие Postgres."""
    names = [
        ("Ищу курьера", None, None),
        ("Кладмен", None, "shop"),
        ("Иван", "Петров", "ivan"),
        ("Работа", "закладки", None),
    ]
    users = []
    for first, last, username in names:
        users.append(await create_user(db_session, first_name=first, last_name=last, username=username))
    await db_session.commit()

    clause = chat_watch_service.suspicious_name_clause(DEFAULT_NAME_PATTERNS)
    listed = set((await db_session.execute(select(User.id).where(clause))).scalars().all())
    live = {u.id for u in users if await chat_watch_service.author_watch_reason(db_session, u.id) is not None}
    assert live == listed == {users[0].id, users[1].id, users[3].id}


async def test_backslash_b_pattern_agrees_between_live_and_preview(db_session):
    """\\b в Postgres — backspace, а не граница слова: оба пути не должны совпасть."""
    author = await create_user(db_session, first_name="дроп")
    await db_session.commit()
    await watch_rules_service.create_pattern(db_session, r"дроп\b", created_by=None)

    # В Python re «дроп\b» совпал бы, в Postgres \b — не граница слова
    assert await chat_watch_service.author_watch_reason(db_session, author.id) is None
    clause = chat_watch_service.suspicious_name_clause((r"дроп\b",))
    assert await db_session.scalar(select(User.id).where(clause, User.id == author.id)) is None


async def test_auto_trust_is_not_granted_while_watched(db_session):
    from app.core.config import settings
    from tests.integration.test_auto_trust_eligibility_verified import seed_safe_results

    chat = await create_chat(
        db_session,
        moderation_safe_streak=settings.TRUST_AUTO_STREAK_THRESHOLD - 1,
        watch_status=ChatWatchStatus.WATCHED,
        watch_reason="r",
    )
    await seed_safe_results(db_session, chat.id)
    await db_session.commit()

    changed = await chat_trust_service.register_moderation_outcome(db_session, chat.id, flagged=False)
    assert changed is False
    chat = await _reload(db_session, chat.id)
    assert chat.is_trusted is False


async def test_false_positive_trust_is_not_granted_while_watched(db_session):
    from app.core.config import settings

    chat = await create_chat(
        db_session,
        moderation_false_positive_count=settings.TRUST_AUTO_FALSE_POSITIVE_THRESHOLD - 1,
        watch_status=ChatWatchStatus.WATCHED,
        watch_reason="r",
    )
    await db_session.commit()

    assert await chat_trust_service.register_false_positive(db_session, chat.id) is False
