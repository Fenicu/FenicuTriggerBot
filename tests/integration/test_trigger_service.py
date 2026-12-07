"""Integration tests for app/services/trigger_service.py."""

from datetime import datetime, timezone

import pytest
from sqlalchemy import select

from app.db.models.moderation_history import ModerationHistory, ModerationStep
from app.db.models.trigger import AccessLevel, MatchType, ModerationStatus, Trigger
from app.services import trigger_service
from app.services.chat_watch_service import WATCH_CATEGORY
from tests.factories import create_banned_chat, create_chat, create_trigger, create_user


# ── create_trigger ───────────────────────────────────────────────────────────


async def test_create_trigger_basic(db_session):
    chat = await create_chat(db_session)
    user = await create_user(db_session)
    await db_session.commit()

    trigger = await trigger_service.create_trigger(
        db_session,
        chat_id=chat.id,
        key_phrase="hello",
        content={"text": "Hello!"},
        created_by=user.id,
        skip_moderation=True,
    )

    assert trigger.id is not None
    assert trigger.chat_id == chat.id
    assert trigger.key_phrase == "hello"
    assert trigger.content == {"text": "Hello!"}
    assert trigger.moderation_status == ModerationStatus.SAFE
    assert trigger.created_by == user.id
    assert trigger.is_deleted is False


async def test_create_trigger_skip_moderation_sets_safe(db_session):
    chat = await create_chat(db_session)
    await db_session.commit()

    trigger = await trigger_service.create_trigger(
        db_session,
        chat_id=chat.id,
        key_phrase="hi",
        content={"text": "Hi!"},
        created_by=None,
        skip_moderation=True,
    )

    assert trigger.moderation_status == ModerationStatus.SAFE


async def test_create_trigger_with_moderation_sets_pending(db_session):
    chat = await create_chat(db_session)
    await db_session.commit()

    trigger = await trigger_service.create_trigger(
        db_session,
        chat_id=chat.id,
        key_phrase="test_mod",
        content={"text": "Some content"},
        created_by=None,
        skip_moderation=False,
    )

    assert trigger.moderation_status == ModerationStatus.PENDING


async def test_create_trigger_with_buttons(db_session):
    chat = await create_chat(db_session)
    await db_session.commit()

    content = {
        "text": "Click below",
        "reply_markup": {
            "inline_keyboard": [
                [{"text": "Google", "url": "https://google.com"}],
                [{"text": "Help", "url": "https://help.com"}],
            ]
        },
    }
    trigger = await trigger_service.create_trigger(
        db_session,
        chat_id=chat.id,
        key_phrase="buttons_test",
        content=content,
        created_by=None,
        skip_moderation=False,
    )

    assert trigger.id is not None
    assert trigger.content["reply_markup"]["inline_keyboard"] is not None


async def test_create_trigger_with_buttons_keeps_urls_in_moderation_text(
    db_session, _mock_broker_for_services, monkeypatch
):
    """URL кнопок доходят до модели в тексте, даже когда анализ ссылок выключен."""
    from app.core.config import settings
    from app.worker.links import extract_links

    monkeypatch.setattr(settings, "LINK_ANALYSIS_ENABLED", False)
    chat = await create_chat(db_session)
    await db_session.commit()

    button_urls = [f"https://button{i}.example/path" for i in range(1, 5)]
    content = {
        "text": "Choose",
        "reply_markup": {
            "inline_keyboard": [
                [{"text": f"Open {i}", "url": url}] for i, url in enumerate(button_urls, start=1)
            ]
        },
    }
    await trigger_service.create_trigger(
        db_session,
        chat_id=chat.id,
        key_phrase="buttons_urls",
        content=content,
        created_by=None,
        skip_moderation=False,
    )

    task = _published_task(_mock_broker_for_services)
    for url in button_urls:
        assert url in task.text_content
    assert "[Open 1](https://button1.example/path)" in task.text_content

    extracted, _ = extract_links(task.text_content)
    assert button_urls == extracted
    assert not any(url.endswith(")") for url in extracted)


async def test_create_trigger_adds_hidden_links_to_moderation_text(db_session, _mock_broker_for_services):
    """URL скрытых text_link-сущностей идут отдельной строкой Hidden links."""
    chat = await create_chat(db_session)
    await db_session.commit()

    content = {
        "text": "click here and here",
        "entities": [
            {"type": "text_link", "url": "https://hidden.example/one", "offset": 0, "length": 10},
            {"type": "text_link", "url": "https://hidden.example/two", "offset": 15, "length": 4},
        ],
    }
    await trigger_service.create_trigger(
        db_session,
        chat_id=chat.id,
        key_phrase="hidden_links",
        content=content,
        created_by=None,
        skip_moderation=False,
    )

    task = _published_task(_mock_broker_for_services)
    assert "Hidden links: https://hidden.example/one | https://hidden.example/two" in task.text_content
    assert task.link_urls == ["https://hidden.example/one", "https://hidden.example/two"]


async def test_create_trigger_with_file_content(db_session):
    chat = await create_chat(db_session)
    await db_session.commit()

    content = {
        "photo": [
            {"file_id": "small_id", "width": 100, "height": 100},
            {"file_id": "large_id", "width": 800, "height": 600},
        ],
        "caption": "A photo",
    }
    trigger = await trigger_service.create_trigger(
        db_session,
        chat_id=chat.id,
        key_phrase="photo_trigger",
        content=content,
        created_by=None,
        skip_moderation=False,
    )

    assert trigger.id is not None
    assert trigger.content["photo"][1]["file_id"] == "large_id"


async def test_create_trigger_adds_history_step(db_session):
    chat = await create_chat(db_session)
    await db_session.commit()

    trigger = await trigger_service.create_trigger(
        db_session,
        chat_id=chat.id,
        key_phrase="hist",
        content={"text": "Test"},
        created_by=None,
        skip_moderation=True,
    )

    stmt = select(ModerationHistory).where(ModerationHistory.trigger_id == trigger.id)
    result = await db_session.execute(stmt)
    history = result.scalars().all()

    assert len(history) >= 1
    assert history[0].step == ModerationStep.CREATED.value


async def test_create_trigger_with_match_type_contains(db_session):
    chat = await create_chat(db_session)
    await db_session.commit()

    trigger = await trigger_service.create_trigger(
        db_session,
        chat_id=chat.id,
        key_phrase="partial",
        content={"text": "Found!"},
        match_type=MatchType.CONTAINS,
        created_by=None,
        skip_moderation=True,
    )

    assert trigger.match_type == MatchType.CONTAINS


# ── get_trigger_by_id ────────────────────────────────────────────────────────


async def test_get_trigger_by_id_existing(db_session):
    chat = await create_chat(db_session)
    trigger = await create_trigger(db_session, chat_id=chat.id)
    await db_session.commit()

    found = await trigger_service.get_trigger_by_id(db_session, trigger.id)
    assert found is not None
    assert found.id == trigger.id


async def test_get_trigger_by_id_nonexistent(db_session):
    found = await trigger_service.get_trigger_by_id(db_session, 999999)
    assert found is None


async def test_get_trigger_by_id_soft_deleted_returns_none(db_session):
    chat = await create_chat(db_session)
    trigger = await create_trigger(db_session, chat_id=chat.id, is_deleted=True, deleted_at=datetime.now(timezone.utc))
    await db_session.commit()

    found = await trigger_service.get_trigger_by_id(db_session, trigger.id)
    assert found is None


# ── get_trigger_by_key ───────────────────────────────────────────────────────


async def test_get_trigger_by_key_existing(db_session):
    chat = await create_chat(db_session)
    trigger = await create_trigger(db_session, chat_id=chat.id, key_phrase="my_key")
    await db_session.commit()

    found = await trigger_service.get_trigger_by_key(db_session, chat.id, "my_key")
    assert found is not None
    assert found.key_phrase == "my_key"


async def test_get_trigger_by_key_nonexistent(db_session):
    chat = await create_chat(db_session)
    await db_session.commit()

    found = await trigger_service.get_trigger_by_key(db_session, chat.id, "nope")
    assert found is None


async def test_get_trigger_by_key_soft_deleted(db_session):
    chat = await create_chat(db_session)
    await create_trigger(
        db_session,
        chat_id=chat.id,
        key_phrase="del_key",
        is_deleted=True,
        deleted_at=datetime.now(timezone.utc),
    )
    await db_session.commit()

    found = await trigger_service.get_trigger_by_key(db_session, chat.id, "del_key")
    assert found is None


# ── get_triggers_by_chat ─────────────────────────────────────────────────────


@pytest.fixture(autouse=True)
def _trigger_cache_miss(_mock_valkey_for_services):
    """Версия и список триггеров читаются одним MGET -- по умолчанию промах мимо кэша."""
    from unittest.mock import AsyncMock

    _mock_valkey_for_services.mget = AsyncMock(return_value=[None, None])


async def test_get_triggers_by_chat_multiple(db_session):
    chat = await create_chat(db_session)
    await create_trigger(db_session, chat_id=chat.id, key_phrase="t1")
    await create_trigger(db_session, chat_id=chat.id, key_phrase="t2")
    await create_trigger(db_session, chat_id=chat.id, key_phrase="t3")
    await db_session.commit()

    triggers = await trigger_service.get_triggers_by_chat(db_session, chat.id)
    assert len(triggers) == 3


async def test_get_triggers_by_chat_excludes_soft_deleted(db_session):
    chat = await create_chat(db_session)
    await create_trigger(db_session, chat_id=chat.id, key_phrase="alive")
    await create_trigger(
        db_session,
        chat_id=chat.id,
        key_phrase="dead",
        is_deleted=True,
        deleted_at=datetime.now(timezone.utc),
    )
    await db_session.commit()

    triggers = await trigger_service.get_triggers_by_chat(db_session, chat.id)
    assert len(triggers) == 1
    assert triggers[0].key_phrase == "alive"


async def test_get_triggers_by_chat_caches_to_valkey(db_session):
    from unittest.mock import AsyncMock
    from app.core.valkey import valkey

    chat = await create_chat(db_session)
    await create_trigger(db_session, chat_id=chat.id, key_phrase="cached")
    await db_session.commit()

    # valkey.get returns None (cache miss) by default via autouse mock
    await trigger_service.get_triggers_by_chat(db_session, chat.id)

    valkey.set.assert_called()
    call_args = valkey.set.call_args
    assert f"triggers:{chat.id}" in call_args[0] or f"triggers:{chat.id}" == call_args[0][0]


async def test_get_triggers_by_chat_empty(db_session):
    chat = await create_chat(db_session)
    await db_session.commit()

    triggers = await trigger_service.get_triggers_by_chat(db_session, chat.id)
    assert triggers == []


# ── delete_trigger_by_id ─────────────────────────────────────────────────────


async def test_delete_trigger_by_id_soft_deletes(db_session):
    chat = await create_chat(db_session)
    trigger = await create_trigger(db_session, chat_id=chat.id)
    await db_session.commit()

    result = await trigger_service.delete_trigger_by_id(db_session, trigger.id)
    assert result is True

    await db_session.refresh(trigger)
    assert trigger.is_deleted is True
    assert trigger.deleted_at is not None


async def test_delete_trigger_by_id_already_deleted(db_session):
    chat = await create_chat(db_session)
    trigger = await create_trigger(
        db_session,
        chat_id=chat.id,
        is_deleted=True,
        deleted_at=datetime.now(timezone.utc),
    )
    await db_session.commit()

    result = await trigger_service.delete_trigger_by_id(db_session, trigger.id)
    assert result is False


async def test_delete_trigger_by_id_nonexistent(db_session):
    result = await trigger_service.delete_trigger_by_id(db_session, 999999)
    assert result is False


# ── delete_trigger_by_key ────────────────────────────────────────────────────


async def test_delete_trigger_by_key_soft_deletes(db_session):
    chat = await create_chat(db_session)
    trigger = await create_trigger(db_session, chat_id=chat.id, key_phrase="to_delete")
    await db_session.commit()

    result = await trigger_service.delete_trigger_by_key(db_session, chat.id, "to_delete")
    assert result is True

    await db_session.refresh(trigger)
    assert trigger.is_deleted is True
    assert trigger.deleted_at is not None


async def test_delete_trigger_by_key_nonexistent(db_session):
    chat = await create_chat(db_session)
    await db_session.commit()

    result = await trigger_service.delete_trigger_by_key(db_session, chat.id, "no_such_key")
    assert result is False


# ── delete_all_triggers_by_chat ──────────────────────────────────────────────


async def test_delete_all_triggers_by_chat(db_session):
    chat = await create_chat(db_session)
    await create_trigger(db_session, chat_id=chat.id, key_phrase="a1")
    await create_trigger(db_session, chat_id=chat.id, key_phrase="a2")
    await create_trigger(db_session, chat_id=chat.id, key_phrase="a3")
    await db_session.commit()

    count = await trigger_service.delete_all_triggers_by_chat(db_session, chat.id)
    assert count == 3

    # All should be soft-deleted now
    stmt = select(Trigger).where(Trigger.chat_id == chat.id, Trigger.is_deleted.is_(False))
    result = await db_session.execute(stmt)
    assert len(result.scalars().all()) == 0


async def test_delete_all_triggers_empty_chat(db_session):
    chat = await create_chat(db_session)
    await db_session.commit()

    count = await trigger_service.delete_all_triggers_by_chat(db_session, chat.id)
    assert count == 0


# ── get_triggers_count ───────────────────────────────────────────────────────


async def test_get_triggers_count_excludes_deleted(db_session):
    chat = await create_chat(db_session)
    await create_trigger(db_session, chat_id=chat.id, key_phrase="c1")
    await create_trigger(db_session, chat_id=chat.id, key_phrase="c2")
    await create_trigger(
        db_session,
        chat_id=chat.id,
        key_phrase="c3_del",
        is_deleted=True,
        deleted_at=datetime.now(timezone.utc),
    )
    await db_session.commit()

    count = await trigger_service.get_triggers_count(db_session, chat.id)
    assert count == 2


async def test_get_triggers_count_empty_chat(db_session):
    chat = await create_chat(db_session)
    await db_session.commit()

    count = await trigger_service.get_triggers_count(db_session, chat.id)
    assert count == 0


# ── get_triggers_paginated ───────────────────────────────────────────────────


async def test_get_triggers_paginated_basic(db_session):
    chat = await create_chat(db_session)
    for i in range(5):
        await create_trigger(db_session, chat_id=chat.id, key_phrase=f"p{i}")
    await db_session.commit()

    triggers, total = await trigger_service.get_triggers_paginated(db_session, chat.id, page=1, page_size=3)
    assert total == 5
    assert len(triggers) == 3


async def test_get_triggers_paginated_second_page(db_session):
    chat = await create_chat(db_session)
    for i in range(5):
        await create_trigger(db_session, chat_id=chat.id, key_phrase=f"pp{i}")
    await db_session.commit()

    triggers, total = await trigger_service.get_triggers_paginated(db_session, chat.id, page=2, page_size=3)
    assert total == 5
    assert len(triggers) == 2


async def test_get_triggers_paginated_excludes_deleted(db_session):
    chat = await create_chat(db_session)
    await create_trigger(db_session, chat_id=chat.id, key_phrase="pag_alive")
    await create_trigger(
        db_session,
        chat_id=chat.id,
        key_phrase="pag_dead",
        is_deleted=True,
        deleted_at=datetime.now(timezone.utc),
    )
    await db_session.commit()

    triggers, total = await trigger_service.get_triggers_paginated(db_session, chat.id, page=1, page_size=10)
    assert total == 1
    assert len(triggers) == 1


# ── get_triggers_filtered ────────────────────────────────────────────────────


async def test_get_triggers_filtered_by_status(db_session):
    chat = await create_chat(db_session)
    await create_trigger(db_session, chat_id=chat.id, key_phrase="f_safe", moderation_status=ModerationStatus.SAFE)
    await create_trigger(
        db_session, chat_id=chat.id, key_phrase="f_pending", moderation_status=ModerationStatus.PENDING
    )
    await db_session.commit()

    triggers, total = await trigger_service.get_triggers_filtered(db_session, page=1, limit=10, status="safe")
    assert total == 1
    assert triggers[0].key_phrase == "f_safe"


async def test_get_triggers_filtered_by_search(db_session):
    chat = await create_chat(db_session)
    await create_trigger(db_session, chat_id=chat.id, key_phrase="hello_world")
    await create_trigger(db_session, chat_id=chat.id, key_phrase="goodbye")
    await db_session.commit()

    triggers, total = await trigger_service.get_triggers_filtered(db_session, page=1, limit=10, search="hello")
    assert total == 1
    assert triggers[0].key_phrase == "hello_world"


async def test_get_triggers_filtered_excludes_soft_deleted(db_session):
    chat = await create_chat(db_session)
    await create_trigger(db_session, chat_id=chat.id, key_phrase="ff_alive")
    await create_trigger(
        db_session,
        chat_id=chat.id,
        key_phrase="ff_dead",
        is_deleted=True,
        deleted_at=datetime.now(timezone.utc),
    )
    await db_session.commit()

    triggers, total = await trigger_service.get_triggers_filtered(db_session, page=1, limit=10)
    assert total == 1


async def test_get_triggers_filtered_excludes_banned_chats(db_session):
    chat = await create_chat(db_session)
    await create_trigger(db_session, chat_id=chat.id, key_phrase="banned_t")
    await create_banned_chat(db_session, chat_id=chat.id)
    await db_session.commit()

    triggers, total = await trigger_service.get_triggers_filtered(db_session, page=1, limit=10)
    assert total == 0


async def test_get_triggers_filtered_shows_banned_chat_when_asked_explicitly(db_session):
    """Карточка забаненного чата обещает N триггеров -- список по chat_id обязан их отдать.

    Счётчик в карточке (get_triggers_count) про бан не знает, поэтому общий фильтр
    'скрыть забаненные' не должен применяться, когда чат запрошен явно.
    """
    chat = await create_chat(db_session)
    await create_trigger(db_session, chat_id=chat.id, key_phrase="banned_t1")
    await create_trigger(db_session, chat_id=chat.id, key_phrase="banned_t2")
    await create_banned_chat(db_session, chat_id=chat.id)
    await db_session.commit()

    triggers, total = await trigger_service.get_triggers_filtered(
        db_session, page=1, limit=10, chat_id=chat.id, active_only=False
    )
    count = await trigger_service.get_triggers_count(db_session, chat.id)

    assert total == count == 2
    assert len(triggers) == 2


async def test_get_triggers_filtered_all_status(db_session):
    chat = await create_chat(db_session)
    await create_trigger(db_session, chat_id=chat.id, key_phrase="all1", moderation_status=ModerationStatus.SAFE)
    await create_trigger(db_session, chat_id=chat.id, key_phrase="all2", moderation_status=ModerationStatus.PENDING)
    await db_session.commit()

    triggers, total = await trigger_service.get_triggers_filtered(db_session, page=1, limit=10, status="all")
    assert total == 2


async def test_get_triggers_filtered_tie_breaker_no_duplicates_no_gaps(db_session):
    """При одинаковом created_at пагинация триггеров не должна давать дублей и пропусков."""
    chat = await create_chat(db_session)
    same_time = datetime(2024, 1, 1, tzinfo=timezone.utc)
    triggers = [
        await create_trigger(db_session, chat_id=chat.id, key_phrase=f"tie_{i}", created_at=same_time) for i in range(4)
    ]
    await db_session.commit()

    page1, total = await trigger_service.get_triggers_filtered(db_session, page=1, limit=2)
    page2, _ = await trigger_service.get_triggers_filtered(db_session, page=2, limit=2)

    ids_page1 = {t.id for t in page1}
    ids_page2 = {t.id for t in page2}

    assert total == 4
    assert len(ids_page1) == 2
    assert len(ids_page2) == 2
    assert ids_page1.isdisjoint(ids_page2)
    assert ids_page1 | ids_page2 == {t.id for t in triggers}


async def test_get_triggers_filtered_numeric_search_matches_id_and_key_phrase(db_session):
    """Числовой поиск должен находить и по точному совпадению ID, и по вхождению цифр в key_phrase."""
    chat = await create_chat(db_session)
    by_id = await create_trigger(db_session, chat_id=chat.id, key_phrase="unrelated_key")
    await db_session.commit()

    # key_phrase содержит число (id триггера by_id) как подстроку — раньше числовой поиск такое не находил
    by_key = await create_trigger(db_session, chat_id=chat.id, key_phrase=f"promo_{by_id.id}_2025")
    await db_session.commit()

    triggers, total = await trigger_service.get_triggers_filtered(db_session, page=1, limit=10, search=str(by_id.id))

    ids = {t.id for t in triggers}
    assert total == 2
    assert by_id.id in ids
    assert by_key.id in ids


# ── get_triggers_stats ───────────────────────────────────────────────────────


async def test_get_triggers_stats_counts_by_status(db_session):
    chat = await create_chat(db_session)
    await create_trigger(db_session, chat_id=chat.id, key_phrase="s1", moderation_status=ModerationStatus.SAFE)
    await create_trigger(db_session, chat_id=chat.id, key_phrase="s2", moderation_status=ModerationStatus.SAFE)
    await create_trigger(db_session, chat_id=chat.id, key_phrase="s3", moderation_status=ModerationStatus.FLAGGED)
    await db_session.commit()

    stats = await trigger_service.get_triggers_stats(db_session)
    assert stats["safe"] == 2
    assert stats["flagged"] == 1
    assert stats["pending"] == 0


async def test_get_triggers_stats_excludes_deleted(db_session):
    chat = await create_chat(db_session)
    await create_trigger(db_session, chat_id=chat.id, key_phrase="st_alive", moderation_status=ModerationStatus.SAFE)
    await create_trigger(
        db_session,
        chat_id=chat.id,
        key_phrase="st_dead",
        moderation_status=ModerationStatus.SAFE,
        is_deleted=True,
        deleted_at=datetime.now(timezone.utc),
    )
    await db_session.commit()

    stats = await trigger_service.get_triggers_stats(db_session)
    assert stats["safe"] == 1


async def test_get_triggers_stats_excludes_banned_chats(db_session):
    chat = await create_chat(db_session)
    await create_trigger(db_session, chat_id=chat.id, key_phrase="ban_stat")
    await create_banned_chat(db_session, chat_id=chat.id)
    await db_session.commit()

    stats = await trigger_service.get_triggers_stats(db_session)
    # Main moderation statuses should be zero since the chat is banned
    assert stats["safe"] == 0
    assert stats["pending"] == 0
    assert stats["flagged"] == 0
    assert stats["deleted"] == 0
    # But banned_chat count should reflect the trigger
    assert stats["banned_chat"] == 1


async def test_get_triggers_stats_deleted_in_banned_chat_counted_in_both(db_session):
    """Триггер, мягко удалённый в забаненном чате, считается И в deleted, И в banned_chat.

    Вкладки пересекаются намеренно -- счётчик обязан совпадать с тем, что реально отдаёт
    список (get_triggers_filtered) для того же status, а список status=deleted показывает
    удалённые триггеры независимо от бана чата (см. defect #7 ревью).
    """
    chat = await create_chat(db_session)
    await create_trigger(
        db_session,
        chat_id=chat.id,
        key_phrase="del_banned",
        is_deleted=True,
        deleted_at=datetime.now(timezone.utc),
    )
    await create_banned_chat(db_session, chat_id=chat.id)
    await db_session.commit()

    stats = await trigger_service.get_triggers_stats(db_session)

    assert stats["banned_chat"] == 1
    assert stats["deleted"] == 1


async def test_get_triggers_stats_deleted_matches_filtered_list_count(db_session):
    """Счётчик deleted должен совпадать с числом записей, которые реально отдаёт список status=deleted."""
    chat = await create_chat(db_session)
    banned_chat = await create_chat(db_session)
    await create_trigger(
        db_session,
        chat_id=chat.id,
        key_phrase="del_plain",
        is_deleted=True,
        deleted_at=datetime.now(timezone.utc),
    )
    await create_trigger(
        db_session,
        chat_id=banned_chat.id,
        key_phrase="del_in_banned",
        is_deleted=True,
        deleted_at=datetime.now(timezone.utc),
    )
    await create_banned_chat(db_session, chat_id=banned_chat.id)
    await db_session.commit()

    stats = await trigger_service.get_triggers_stats(db_session)
    _, list_total = await trigger_service.get_triggers_filtered(db_session, page=1, limit=100, status="deleted")

    assert stats["deleted"] == list_total == 2


# ── approve_trigger ──────────────────────────────────────────────────────────


async def test_approve_trigger(db_session):
    chat = await create_chat(db_session)
    user = await create_user(db_session)
    admin = await create_user(db_session, first_name="Admin")
    trigger = await create_trigger(
        db_session,
        chat_id=chat.id,
        user_id=user.id,
        moderation_status=ModerationStatus.PENDING,
    )
    await db_session.commit()

    admin_id = admin.id
    result = await trigger_service.approve_trigger(db_session, trigger.id, admin_id)
    assert result is not None
    assert result.moderation_status == ModerationStatus.SAFE
    assert f"Admin {admin_id}" in result.moderation_reason


async def test_approve_trigger_nonexistent(db_session):
    result = await trigger_service.approve_trigger(db_session, 999999, admin_id=1)
    assert result is None


async def test_approve_trigger_flagged_increments_chat_false_positive_count(db_session):
    """Одобрение FLAGGED-триггера — ложное срабатывание модерации, счётчик чата растёт."""
    chat = await create_chat(db_session)
    user = await create_user(db_session)
    admin = await create_user(db_session, first_name="Admin")
    trigger = await create_trigger(
        db_session,
        chat_id=chat.id,
        user_id=user.id,
        moderation_status=ModerationStatus.FLAGGED,
    )
    await db_session.commit()

    await trigger_service.approve_trigger(db_session, trigger.id, admin.id)

    await db_session.refresh(chat)
    assert chat.moderation_false_positive_count == 1


async def test_approve_watch_cards_does_not_count_false_positives_or_build_trust(db_session, monkeypatch):
    """Одобрение Watch-карточек не накручивает счётчик и не выдаёт доверие после снятия."""
    from app.core.config import settings

    monkeypatch.setattr(settings, "TRUST_AUTO_FALSE_POSITIVE_THRESHOLD", 3)
    chat = await create_chat(db_session, moderation_false_positive_count=0)
    user = await create_user(db_session)
    admin = await create_user(db_session, first_name="Admin")
    triggers = [
        await create_trigger(
            db_session,
            chat_id=chat.id,
            user_id=user.id,
            moderation_status=ModerationStatus.FLAGGED,
            moderation_category=WATCH_CATEGORY,
        )
        for _ in range(4)
    ]
    await db_session.commit()

    for trigger in triggers[:3]:
        await trigger_service.approve_trigger(db_session, trigger.id, admin.id)

    await db_session.refresh(chat)
    assert chat.moderation_false_positive_count == 0
    assert chat.is_trusted is False

    # Снятие наблюдения не превращает следующее одобрение Watch-карточки в выдачу доверия
    chat.watch_status = "cleared"
    await db_session.commit()
    await trigger_service.approve_trigger(db_session, triggers[3].id, admin.id)

    await db_session.refresh(chat)
    assert chat.moderation_false_positive_count == 0
    assert chat.is_trusted is False


async def test_approve_trigger_concurrent_second_call_does_not_double_count(_async_engine, db_session):
    """Гонка: два администратора одновременно одобряют один и тот же FLAGGED-триггер.

    Симулируется двумя реальными сессиями на одном движке -- обе загружают триггер до
    того, как первая его меняет, поэтому вторая держит устаревший (FLAGGED) объект.
    Условный UPDATE должен поймать это на уровне БД (см. defect #2 ревью): второй вызов
    не находит FLAGGED-строку и не задваивает счётчик ложных срабатываний.
    """
    from sqlalchemy.ext.asyncio import async_sessionmaker

    chat = await create_chat(db_session)
    user = await create_user(db_session)
    admin = await create_user(db_session, first_name="Admin")
    trigger = await create_trigger(
        db_session,
        chat_id=chat.id,
        user_id=user.id,
        moderation_status=ModerationStatus.FLAGGED,
    )
    await db_session.commit()

    factory = async_sessionmaker(_async_engine, expire_on_commit=False)
    async with factory() as session_b:
        await session_b.get(Trigger, trigger.id)

        result_a = await trigger_service.approve_trigger(db_session, trigger.id, admin.id)
        assert result_a.moderation_status == ModerationStatus.SAFE

        result_b = await trigger_service.approve_trigger(session_b, trigger.id, admin.id)
        assert result_b is not None
        assert result_b.moderation_status == ModerationStatus.SAFE

    await db_session.refresh(chat)
    assert chat.moderation_false_positive_count == 1


async def test_approve_trigger_already_safe_does_not_change_false_positive_count(db_session):
    """Повторное одобрение уже-Safe триггера не считается ложным срабатыванием."""
    chat = await create_chat(db_session)
    user = await create_user(db_session)
    admin = await create_user(db_session, first_name="Admin")
    trigger = await create_trigger(
        db_session,
        chat_id=chat.id,
        user_id=user.id,
        moderation_status=ModerationStatus.SAFE,
    )
    await db_session.commit()

    await trigger_service.approve_trigger(db_session, trigger.id, admin.id)

    await db_session.refresh(chat)
    assert chat.moderation_false_positive_count == 0


# ── requeue_trigger ──────────────────────────────────────────────────────────


async def test_requeue_trigger(db_session):
    chat = await create_chat(db_session)
    trigger = await create_trigger(
        db_session,
        chat_id=chat.id,
        moderation_status=ModerationStatus.FLAGGED,
    )
    await db_session.commit()

    result = await trigger_service.requeue_trigger(db_session, trigger.id)
    assert result is not None
    assert result.moderation_status == ModerationStatus.PENDING


async def test_requeue_trigger_nonexistent(db_session):
    result = await trigger_service.requeue_trigger(db_session, 999999)
    assert result is None


# ── increment_usage ──────────────────────────────────────────────────────────


async def test_increment_usage(db_session):
    chat = await create_chat(db_session)
    trigger = await create_trigger(db_session, chat_id=chat.id)
    await db_session.commit()

    assert trigger.usage_count == 0

    await trigger_service.increment_usage(db_session, trigger.id)

    await db_session.refresh(trigger)
    assert trigger.usage_count == 1


async def test_increment_usage_multiple_times(db_session):
    chat = await create_chat(db_session)
    trigger = await create_trigger(db_session, chat_id=chat.id)
    await db_session.commit()

    for _ in range(3):
        await trigger_service.increment_usage(db_session, trigger.id)

    await db_session.refresh(trigger)
    assert trigger.usage_count == 3


# ── bulk_remoderate_safe ─────────────────────────────────────────────────────


async def test_bulk_remoderate_safe(db_session):
    chat = await create_chat(db_session)
    await create_trigger(
        db_session,
        chat_id=chat.id,
        key_phrase="bs1",
        moderation_status=ModerationStatus.SAFE,
    )
    await create_trigger(
        db_session,
        chat_id=chat.id,
        key_phrase="bs2",
        moderation_status=ModerationStatus.SAFE,
    )
    await db_session.commit()

    count = await trigger_service.bulk_remoderate_safe(db_session)
    assert count == 2


async def test_bulk_remoderate_excludes_deleted(db_session):
    chat = await create_chat(db_session)
    await create_trigger(
        db_session,
        chat_id=chat.id,
        key_phrase="brd_alive",
        moderation_status=ModerationStatus.SAFE,
    )
    await create_trigger(
        db_session,
        chat_id=chat.id,
        key_phrase="brd_dead",
        moderation_status=ModerationStatus.SAFE,
        is_deleted=True,
        deleted_at=datetime.now(timezone.utc),
    )
    await db_session.commit()

    count = await trigger_service.bulk_remoderate_safe(db_session)
    assert count == 1


async def test_bulk_remoderate_excludes_banned_chats(db_session):
    chat = await create_chat(db_session)
    await create_trigger(
        db_session,
        chat_id=chat.id,
        key_phrase="brb",
        moderation_status=ModerationStatus.SAFE,
    )
    await create_banned_chat(db_session, chat_id=chat.id)
    await db_session.commit()

    count = await trigger_service.bulk_remoderate_safe(db_session)
    assert count == 0


async def test_bulk_remoderate_empty(db_session):
    count = await trigger_service.bulk_remoderate_safe(db_session)
    assert count == 0


async def test_bulk_remoderate_excludes_flagged_status(db_session):
    chat = await create_chat(db_session)
    await create_trigger(
        db_session,
        chat_id=chat.id,
        key_phrase="flagged_one",
        moderation_status=ModerationStatus.FLAGGED,
    )
    await db_session.commit()

    count = await trigger_service.bulk_remoderate_safe(db_session)
    assert count == 0


# ── Edge cases ───────────────────────────────────────────────────────────────


async def test_delete_trigger_by_key_clears_cache(db_session):
    from app.core.valkey import valkey

    chat = await create_chat(db_session)
    await create_trigger(db_session, chat_id=chat.id, key_phrase="cache_del")
    await db_session.commit()

    await trigger_service.delete_trigger_by_key(db_session, chat.id, "cache_del")
    valkey.delete.assert_called()


async def test_get_triggers_filtered_by_created_by(db_session):
    """Фильтр created_by отдаёт только триггеры конкретного автора."""
    chat = await create_chat(db_session)
    author = await create_user(db_session)
    other = await create_user(db_session)
    await create_trigger(db_session, chat_id=chat.id, key_phrase="mine", user_id=author.id)
    await create_trigger(db_session, chat_id=chat.id, key_phrase="not_mine", user_id=other.id)
    await db_session.commit()

    triggers, total = await trigger_service.get_triggers_filtered(db_session, page=1, limit=10, created_by=author.id)

    assert total == 1
    assert triggers[0].key_phrase == "mine"
    assert triggers[0].created_by == author.id


async def test_get_triggers_filtered_by_created_by_no_triggers(db_session):
    """У автора без триггеров фильтр created_by отдаёт пустой список, не падает."""
    chat = await create_chat(db_session)
    user = await create_user(db_session)
    await create_trigger(db_session, chat_id=chat.id, key_phrase="someone_elses")
    await db_session.commit()

    triggers, total = await trigger_service.get_triggers_filtered(db_session, page=1, limit=10, created_by=user.id)

    assert total == 0
    assert triggers == []


async def test_get_triggers_filtered_by_created_by_combines_with_chat_id(db_session):
    """created_by комбинируется с остальными фильтрами (chat_id), не ломая их."""
    chat1 = await create_chat(db_session)
    chat2 = await create_chat(db_session)
    author = await create_user(db_session)
    await create_trigger(db_session, chat_id=chat1.id, key_phrase="in_chat1", user_id=author.id)
    await create_trigger(db_session, chat_id=chat2.id, key_phrase="in_chat2", user_id=author.id)
    await db_session.commit()

    triggers, total = await trigger_service.get_triggers_filtered(
        db_session, page=1, limit=10, created_by=author.id, chat_id=chat1.id
    )

    assert total == 1
    assert triggers[0].key_phrase == "in_chat1"


# ── get_user_trigger_chats ───────────────────────────────────────────────────


async def test_get_user_trigger_chats_returns_counts_sorted_desc(db_session):
    """Чаты сортируются по убыванию количества живых триггеров."""
    author = await create_user(db_session)
    chat_a = await create_chat(db_session, title="Chat A")
    chat_b = await create_chat(db_session, title="Chat B")
    await create_trigger(db_session, chat_id=chat_a.id, key_phrase="a1", user_id=author.id)
    await create_trigger(db_session, chat_id=chat_b.id, key_phrase="b1", user_id=author.id)
    await create_trigger(db_session, chat_id=chat_b.id, key_phrase="b2", user_id=author.id)
    await db_session.commit()

    stats = await trigger_service.get_user_trigger_chats(db_session, author.id)

    assert [s.chat_id for s in stats] == [chat_b.id, chat_a.id]
    assert stats[0].trigger_count == 2
    assert stats[0].chat_title == "Chat B"
    assert stats[1].trigger_count == 1


async def test_get_user_trigger_chats_excludes_soft_deleted_from_count(db_session):
    """Мягко удалённые триггеры не входят в счётчик живых."""
    author = await create_user(db_session)
    chat = await create_chat(db_session)
    await create_trigger(db_session, chat_id=chat.id, key_phrase="alive", user_id=author.id)
    await create_trigger(
        db_session,
        chat_id=chat.id,
        key_phrase="dead",
        user_id=author.id,
        is_deleted=True,
        deleted_at=datetime.now(timezone.utc),
    )
    await db_session.commit()

    stats = await trigger_service.get_user_trigger_chats(db_session, author.id)

    assert len(stats) == 1
    assert stats[0].chat_id == chat.id
    assert stats[0].trigger_count == 1


async def test_get_user_trigger_chats_empty_for_user_without_triggers(db_session):
    """У автора без триггеров -- пустой список, без падения."""
    user = await create_user(db_session)
    await db_session.commit()

    stats = await trigger_service.get_user_trigger_chats(db_session, user.id)

    assert stats == []


async def test_get_user_trigger_chats_includes_banned_chat(db_session):
    """Забаненный чат не исключается -- админ смотрит полную историю автора."""
    author = await create_user(db_session)
    chat = await create_chat(db_session)
    await create_trigger(db_session, chat_id=chat.id, key_phrase="in_banned", user_id=author.id)
    await create_banned_chat(db_session, chat_id=chat.id)
    await db_session.commit()

    stats = await trigger_service.get_user_trigger_chats(db_session, author.id)

    assert len(stats) == 1
    assert stats[0].chat_id == chat.id
    assert stats[0].trigger_count == 1


async def test_get_triggers_filtered_by_chat_id(db_session):
    chat1 = await create_chat(db_session)
    chat2 = await create_chat(db_session)
    await create_trigger(db_session, chat_id=chat1.id, key_phrase="fc1")
    await create_trigger(db_session, chat_id=chat2.id, key_phrase="fc2")
    await db_session.commit()

    triggers, total = await trigger_service.get_triggers_filtered(db_session, page=1, limit=10, chat_id=chat1.id)
    assert total == 1
    assert triggers[0].key_phrase == "fc1"


async def test_update_trigger_basic(db_session):
    chat = await create_chat(db_session)
    trigger = await create_trigger(db_session, chat_id=chat.id, key_phrase="old_key")
    await db_session.commit()

    updated = await trigger_service.update_trigger(db_session, trigger.id, key_phrase="new_key")
    assert updated is not None
    assert updated.key_phrase == "new_key"


async def test_update_trigger_nonexistent(db_session):
    result = await trigger_service.update_trigger(db_session, 999999, key_phrase="nope")
    assert result is None


# ── Utility functions ────────────────────────────────────────────────────────


async def test_get_file_id_from_content_photo():
    content = {"photo": [{"file_id": "sm"}, {"file_id": "lg"}]}
    assert trigger_service.get_file_id_from_content(content) == "lg"


async def test_get_file_id_from_content_video():
    content = {"video": {"file_id": "vid123"}}
    assert trigger_service.get_file_id_from_content(content) == "vid123"


async def test_get_file_id_from_content_none():
    content = {"text": "no file"}
    assert trigger_service.get_file_id_from_content(content) is None


async def test_get_file_type_from_content():
    assert trigger_service.get_file_type_from_content({"sticker": {"file_id": "s"}}) == "sticker"
    assert trigger_service.get_file_type_from_content({"text": "hi"}) is None


async def test_get_file_info_from_content():
    file_id, file_type = trigger_service.get_file_info_from_content({"animation": {"file_id": "anim1"}})
    assert file_id == "anim1"
    assert file_type == "animation"


async def test_validate_regex_valid():
    result = await trigger_service.validate_regex(r"\d+")
    assert result is None


async def test_validate_regex_invalid():
    result = await trigger_service.validate_regex(r"[invalid")
    assert result is not None
    assert "Invalid regex" in result


async def test_validate_regex_too_long():
    result = await trigger_service.validate_regex("a" * 600)
    assert result is not None
    assert "too long" in result


# ── Trigger.rich default + create_trigger(rich=True) ─────────────────────────


async def test_create_trigger_with_rich_flag(db_session):
    """create_trigger с rich=True должен сохранять Trigger.rich == True."""
    chat = await create_chat(db_session)
    await db_session.commit()

    trigger = await trigger_service.create_trigger(
        db_session,
        chat_id=chat.id,
        key_phrase="rich_flag_test",
        content={"text": "<h1>Hello</h1>"},
        created_by=None,
        skip_moderation=True,
        rich=True,
    )

    assert trigger.rich is True
    assert trigger.is_template is False  # rich не форсирует is_template на уровне сервиса


async def test_trigger_rich_defaults_to_false(db_session):
    chat = await create_chat(db_session)
    await db_session.commit()

    trigger = Trigger(
        chat_id=chat.id,
        key_phrase="rich_default_test",
        content={"text": "x"},
    )
    db_session.add(trigger)
    await db_session.flush()
    await db_session.commit()
    await db_session.refresh(trigger)

    assert trigger.rich is False


# ── get_triggers_by_chat: rich сохраняется через кэш (8a) ─────────────────────


async def test_get_triggers_by_chat_rich_survives_cache_roundtrip(db_session, _mock_valkey_for_services):
    """rich=True должен сохраняться после сериализации в Valkey и десериализации обратно.

    Первый вызов — cache miss → читает из БД, сериализует в Valkey.
    Второй вызов — cache hit → десериализует из Valkey.
    На обоих этапах trigger.rich должен быть True.
    """
    import json

    chat = await create_chat(db_session)
    await trigger_service.create_trigger(
        db_session,
        chat_id=chat.id,
        key_phrase="rich_cache_test",
        content={"text": "<h1>Hello</h1>"},
        created_by=None,
        skip_moderation=True,
        rich=True,
    )
    await db_session.commit()

    # Первый вызов — cache miss (mock.get возвращает None по умолчанию)
    triggers_first = await trigger_service.get_triggers_by_chat(db_session, chat.id)
    assert len(triggers_first) == 1
    assert triggers_first[0].rich is True, "rich должен быть True при первом (DB) вызове"

    # Извлекаем сериализованные данные, сохранённые в mock.set
    set_call = _mock_valkey_for_services.set.call_args
    cache_key, serialized_json = set_call[0][0], set_call[0][1]

    # Настраиваем mock.mget вернуть эти данные при следующем вызове (версия не менялась)
    _mock_valkey_for_services.mget = __import__("unittest.mock", fromlist=["AsyncMock"]).AsyncMock(
        return_value=[None, serialized_json]
    )

    # Второй вызов — cache hit
    triggers_second = await trigger_service.get_triggers_by_chat(db_session, chat.id)
    assert len(triggers_second) == 1
    assert triggers_second[0].rich is True, "rich должен быть True после десериализации из Valkey"


# ── rich content degraded before moderation ──────────────────────────────────


def _published_task(mock_broker):
    """Извлечь TriggerModerationTask из вызова broker.publish."""
    mock_broker.publish.assert_awaited()
    return mock_broker.publish.call_args[0][0]


async def test_create_trigger_rich_degrades_text_for_moderation(db_session, _mock_broker_for_services):
    chat = await create_chat(db_session)
    await db_session.commit()

    content = {"text": '<h1>Spam</h1><p>buy <b>now</b> <a href="https://x">link</a></p>'}
    await trigger_service.create_trigger(
        db_session,
        chat_id=chat.id,
        key_phrase="rich_spam",
        content=content,
        created_by=None,
        skip_moderation=False,
        rich=True,
    )

    task = _published_task(_mock_broker_for_services)
    # Структурные теги срезаны
    assert "<h1>" not in task.text_content
    assert "<p>" not in task.text_content
    # Текст и ссылка сохранены (degrade оставляет текст и <a href>)
    assert "Spam" in task.text_content
    assert "link" in task.text_content
    assert "https://x" in task.text_content


async def test_create_trigger_non_rich_text_passes_through(db_session, _mock_broker_for_services):
    chat = await create_chat(db_session)
    await db_session.commit()

    content = {"text": "<h1>Spam</h1> buy now"}
    await trigger_service.create_trigger(
        db_session,
        chat_id=chat.id,
        key_phrase="plain_text",
        content=content,
        created_by=None,
        skip_moderation=False,
        rich=False,
    )

    task = _published_task(_mock_broker_for_services)
    # Для не-rich триггера degrade не применяется — текст уходит как есть
    assert task.text_content == "<h1>Spam</h1> buy now"


async def test_requeue_trigger_rich_degrades_text_for_moderation(db_session, _mock_broker_for_services):
    chat = await create_chat(db_session)
    trigger = await create_trigger(
        db_session,
        chat_id=chat.id,
        key_phrase="rich_requeue",
        content={"text": '<h1>Spam</h1><p>buy <a href="https://x">link</a></p>'},
        rich=True,
    )
    await db_session.commit()
    _mock_broker_for_services.publish.reset_mock()

    await trigger_service.requeue_trigger(db_session, trigger.id)

    task = _published_task(_mock_broker_for_services)
    assert "<h1>" not in task.text_content
    assert "<p>" not in task.text_content
    assert "Spam" in task.text_content
    assert "link" in task.text_content


async def test_bulk_remoderate_rich_degrades_text_for_moderation(db_session, _mock_broker_for_services):
    chat = await create_chat(db_session)
    await create_trigger(
        db_session,
        chat_id=chat.id,
        key_phrase="rich_bulk",
        content={"text": '<h1>Spam</h1><p>buy <a href="https://x">link</a></p>'},
        rich=True,
        moderation_status=ModerationStatus.SAFE,
    )
    await db_session.commit()
    _mock_broker_for_services.publish.reset_mock()

    count = await trigger_service.bulk_remoderate_safe(db_session)
    assert count == 1

    task = _published_task(_mock_broker_for_services)
    assert "<h1>" not in task.text_content
    assert "<p>" not in task.text_content
    assert "Spam" in task.text_content
    assert "link" in task.text_content


# ── защита от полных клонов ──────────────────────────────────────────────────


async def test_create_trigger_rejects_full_clone(db_session):
    """Повторное создание с тем же ключом и контентом отклоняется."""
    chat = await create_chat(db_session)
    user = await create_user(db_session)
    await db_session.commit()

    first = await trigger_service.create_trigger(
        db_session,
        chat_id=chat.id,
        key_phrase="ссылки",
        content={"text": "спам"},
        created_by=user.id,
        skip_moderation=True,
    )

    with pytest.raises(trigger_service.DuplicateTriggerError) as exc:
        await trigger_service.create_trigger(
            db_session,
            chat_id=chat.id,
            key_phrase="ссылки",
            content={"text": "спам"},
            created_by=user.id,
            skip_moderation=True,
        )

    assert exc.value.existing_id == first.id

    rows = (await db_session.execute(select(Trigger).where(Trigger.chat_id == chat.id))).scalars().all()
    assert len(rows) == 1


async def test_create_trigger_allows_same_key_different_content(db_session):
    """Одинаковый ключ с разным контентом — это фича, не клон."""
    chat = await create_chat(db_session)
    user = await create_user(db_session)
    await db_session.commit()

    await trigger_service.create_trigger(
        db_session,
        chat_id=chat.id,
        key_phrase="привет",
        content={"text": "первый ответ"},
        created_by=user.id,
        skip_moderation=True,
    )
    await trigger_service.create_trigger(
        db_session,
        chat_id=chat.id,
        key_phrase="привет",
        content={"text": "второй ответ"},
        created_by=user.id,
        skip_moderation=True,
    )

    rows = (await db_session.execute(select(Trigger).where(Trigger.chat_id == chat.id))).scalars().all()
    assert len(rows) == 2


async def test_create_trigger_allows_clone_of_deleted(db_session):
    """Удалённый триггер не мешает создать такой же заново."""
    chat = await create_chat(db_session)
    user = await create_user(db_session)
    await db_session.commit()

    first = await trigger_service.create_trigger(
        db_session,
        chat_id=chat.id,
        key_phrase="дубль",
        content={"text": "текст"},
        created_by=user.id,
        skip_moderation=True,
    )
    first.is_deleted = True
    await db_session.commit()

    again = await trigger_service.create_trigger(
        db_session,
        chat_id=chat.id,
        key_phrase="дубль",
        content={"text": "текст"},
        created_by=user.id,
        skip_moderation=True,
    )
    assert again.id != first.id


async def test_create_trigger_clone_differs_by_match_type(db_session):
    """Тот же ключ и контент, но другой тип совпадения — не клон."""
    chat = await create_chat(db_session)
    user = await create_user(db_session)
    await db_session.commit()

    await trigger_service.create_trigger(
        db_session,
        chat_id=chat.id,
        key_phrase="слово",
        content={"text": "ответ"},
        match_type=MatchType.EXACT,
        created_by=user.id,
        skip_moderation=True,
    )
    await trigger_service.create_trigger(
        db_session,
        chat_id=chat.id,
        key_phrase="слово",
        content={"text": "ответ"},
        match_type=MatchType.CONTAINS,
        created_by=user.id,
        skip_moderation=True,
    )

    rows = (await db_session.execute(select(Trigger).where(Trigger.chat_id == chat.id))).scalars().all()
    assert len(rows) == 2
