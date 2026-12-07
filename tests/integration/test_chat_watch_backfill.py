"""Разовый backfill наблюдения по существующим данным (app.services.chat_watch_backfill)."""

import io
from unittest.mock import AsyncMock

import pytest
from app.db.models.chat import Chat, ChatWatchStatus
from app.db.models.trigger import ModerationStatus
from app.services import chat_trust_service, chat_watch_backfill, chat_watch_service

from tests.factories import create_banned_chat, create_chat, create_trigger, create_user


@pytest.fixture(autouse=True)
def externals(monkeypatch):
    monkeypatch.setattr(chat_trust_service, "bot", AsyncMock())
    card = AsyncMock()
    monkeypatch.setattr(chat_watch_service, "publish_chat_watch_card", card)
    sleep = AsyncMock()
    monkeypatch.setattr(chat_watch_backfill.asyncio, "sleep", sleep)
    return {"card": card, "sleep": sleep}


@pytest.fixture
async def world(db_session):
    courier = await create_user(db_session, first_name="Ищу курьера")
    offender = await create_user(db_session, first_name="Shop")
    ordinary = await create_user(db_session)

    shop = await create_chat(db_session, title="Shop main")
    await create_trigger(
        db_session, shop.id, offender.id, moderation_status=ModerationStatus.FLAGGED, moderation_reason="Drugs: x"
    )
    await create_banned_chat(db_session, shop.id)

    by_name = await create_chat(db_session, title="Courier chat")
    await create_trigger(db_session, by_name.id, courier.id)
    await create_trigger(db_session, by_name.id, ordinary.id)
    await create_trigger(db_session, by_name.id, ordinary.id, is_deleted=True)

    reserve = await create_chat(db_session, title="Reserve")
    await create_trigger(db_session, reserve.id, offender.id)

    cleared = await create_chat(db_session, watch_status=ChatWatchStatus.CLEARED)
    await create_trigger(db_session, cleared.id, courier.id)

    watched = await create_chat(db_session, watch_status=ChatWatchStatus.WATCHED, watch_reason="r")
    await create_trigger(db_session, watched.id, courier.id)

    other_banned = await create_chat(db_session)
    await create_trigger(db_session, other_banned.id, courier.id)
    await create_banned_chat(db_session, other_banned.id)

    only_deleted = await create_chat(db_session)
    await create_trigger(db_session, only_deleted.id, courier.id, is_deleted=True)

    plain = await create_chat(db_session)
    await create_trigger(db_session, plain.id, ordinary.id)
    await db_session.commit()
    return {"by_name": by_name.id, "reserve": reserve.id, "plain": plain.id, "courier": courier.id}


async def test_collect_finds_both_signals_only_in_eligible_chats(db_session, world):
    candidates = await chat_watch_backfill.collect_candidates(db_session)

    by_id = {c.chat_id: c for c in candidates}
    assert set(by_id) == {world["by_name"], world["reserve"]}
    assert "подозрительное имя" in by_id[world["by_name"]].reason
    assert str(world["courier"]) in by_id[world["by_name"]].reason
    assert by_id[world["by_name"]].triggers == 2
    assert by_id[world["by_name"]].title == "Courier chat"
    assert "Shop main" in by_id[world["reserve"]].reason


async def test_dry_run_skips_chats_matched_only_by_service_identities(db_session, world):
    anonymous = await create_user(db_session, id=1087968824)
    channel = await create_user(db_session, id=136817688, first_name="Ищу курьера")
    shop = await create_chat(db_session, title="Another shop")
    await create_trigger(
        db_session, shop.id, anonymous.id, moderation_status=ModerationStatus.FLAGGED, moderation_reason="Drugs: x"
    )
    await create_banned_chat(db_session, shop.id)
    by_anonymous = await create_chat(db_session, title="Anonymous admins")
    await create_trigger(db_session, by_anonymous.id, anonymous.id)
    by_channel = await create_chat(db_session, title="Channel posts")
    await create_trigger(db_session, by_channel.id, channel.id)
    await db_session.commit()

    result = await chat_watch_backfill.run(db_session, dry_run=True, delay=0, out=io.StringIO())

    # Настоящие нарушитель и подозрительное имя из тех же данных остаются в списке
    assert sorted(result) == sorted([world["by_name"], world["reserve"]])


async def test_dry_run_prints_and_changes_nothing(db_session, world, externals):
    out = io.StringIO()

    result = await chat_watch_backfill.run(db_session, dry_run=True, delay=3.0, out=out)

    assert len(result) == 2
    text = out.getvalue()
    assert str(world["by_name"]) in text
    assert "Courier chat" in text
    assert "подозрительное имя" in text
    assert "2" in text
    externals["card"].assert_not_awaited()
    chat = await db_session.get(Chat, world["by_name"])
    await db_session.refresh(chat)
    assert chat.watch_status is None


async def test_real_run_watches_and_posts_cards_with_delay(db_session, world, externals):
    out = io.StringIO()

    result = await chat_watch_backfill.run(db_session, dry_run=False, delay=3.0, out=out)

    assert sorted(result) == sorted([world["by_name"], world["reserve"]])
    for chat_id in result:
        chat = await db_session.get(Chat, chat_id)
        await db_session.refresh(chat)
        assert chat.watch_status == ChatWatchStatus.WATCHED
    assert externals["card"].await_count == 2
    externals["sleep"].assert_awaited_with(3.0)

    # Повторный прогон ничего не делает: чаты уже под наблюдением
    assert await chat_watch_backfill.run(db_session, dry_run=False, delay=3.0, out=io.StringIO()) == []


def test_parse_args():
    args = chat_watch_backfill.parse_args(["--dry-run", "--delay", "5"])
    assert args.dry_run is True
    assert args.delay == 5.0
    assert chat_watch_backfill.parse_args([]).dry_run is False
