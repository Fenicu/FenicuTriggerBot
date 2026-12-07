"""Кэш счётчиков страницы наблюдения: попадание и сброс при правке шаблонов."""

from app.services import watch_admin_service, watch_rules_service

from tests.factories import create_user


async def test_summary_is_cached_and_invalidated(db_session, valkey_client, monkeypatch):
    monkeypatch.setattr(watch_admin_service, "valkey", valkey_client)
    await valkey_client.flushdb()

    assert (await watch_admin_service.get_summary(db_session)).suspicious_users == 0

    await create_user(db_session, first_name="Кладмен")
    await db_session.commit()

    # Кэш отдаёт прежний счётчик, хотя в базе уже есть совпадение
    assert (await watch_admin_service.get_summary(db_session)).suspicious_users == 0

    await watch_admin_service.invalidate_watch_cache()
    assert (await watch_admin_service.get_summary(db_session)).suspicious_users == 1


async def test_pattern_counts_are_cached_and_invalidated(db_session, valkey_client, monkeypatch):
    monkeypatch.setattr(watch_admin_service, "valkey", valkey_client)
    await valkey_client.flushdb()

    assert await watch_admin_service.pattern_counts_cached(db_session, ["кладмен"]) == [0]

    await create_user(db_session, first_name="Кладмен")
    await db_session.commit()
    assert await watch_admin_service.pattern_counts_cached(db_session, ["кладмен"]) == [0]

    await watch_admin_service.invalidate_watch_cache()
    assert await watch_admin_service.pattern_counts_cached(db_session, ["кладмен"]) == [1]


async def test_pattern_crud_invalidates_watch_cache(db_session, valkey_client, monkeypatch):
    monkeypatch.setattr(watch_admin_service, "valkey", valkey_client)
    await valkey_client.flushdb()
    await watch_admin_service.pattern_counts_cached(db_session, ["кладмен"])
    assert await valkey_client.exists(watch_admin_service.WATCH_PATTERN_COUNTS_CACHE_KEY) == 1

    created = await watch_rules_service.create_pattern(db_session, "дроп", created_by=None)
    assert await valkey_client.exists(watch_admin_service.WATCH_PATTERN_COUNTS_CACHE_KEY) == 0

    await watch_admin_service.pattern_counts_cached(db_session, ["кладмен"])
    await watch_rules_service.update_pattern(db_session, created.id, is_enabled=False)
    assert await valkey_client.exists(watch_admin_service.WATCH_PATTERN_COUNTS_CACHE_KEY) == 0

    await watch_admin_service.pattern_counts_cached(db_session, ["кладмен"])
    await watch_rules_service.delete_pattern(db_session, created.id)
    assert await valkey_client.exists(watch_admin_service.WATCH_PATTERN_COUNTS_CACHE_KEY) == 0
