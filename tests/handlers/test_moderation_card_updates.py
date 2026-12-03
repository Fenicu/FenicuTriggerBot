"""Подписчик q.moderation.card_updates правит открытые карточки по решению, принятому вне их кнопок."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from aiogram.exceptions import TelegramBadRequest, TelegramRetryAfter
from aiogram.types import InputMediaPhoto
from app.bot.handlers.moderation import handle_card_update as _handle_card_update
from app.db.models.moderation_card import ModerationCard, ModerationCardKind
from app.schemas.moderation import ModerationCardUpdate
from faststream.exceptions import NackMessage
from sqlalchemy import select

CHANNEL = -1001234567890
CHAT = -100900


async def _add(session, message_id: int, **overrides) -> None:
    values = {
        "kind": ModerationCardKind.TRIGGER,
        "chat_id": CHAT,
        "trigger_id": 10,
        "channel_id": CHANNEL,
        "message_id": message_id,
        "html": f"<p>card {message_id}</p>",
    }
    values.update(overrides)
    session.add(ModerationCard(**values))
    await session.commit()


async def _by_message(session) -> dict[int, ModerationCard]:
    session.expire_all()
    rows = (await session.execute(select(ModerationCard))).scalars()
    return {c.message_id: c for c in rows}


@pytest.fixture
def bot():
    mock = MagicMock()
    mock.edit_message_text = AsyncMock()
    with patch("app.bot.handlers.moderation.bot", mock):
        yield mock


def _edits(bot) -> dict[int, list]:
    edits: dict[int, list] = {}
    for call in bot.edit_message_text.await_args_list:
        edits.setdefault(call.kwargs["message_id"], []).append(call.kwargs)
    return edits


def _bad_request(text: str) -> TelegramBadRequest:
    return TelegramBadRequest(method=MagicMock(), message=f"Bad Request: {text}")


async def test_trigger_decision_edits_open_cards_and_closes_them(db_session, bot):
    await _add(db_session, 1)
    await _add(db_session, 2, media_file_id="PHOTO1", media_type="photo")
    await _add(db_session, 3, trigger_id=11)
    await _add(db_session, 4, is_open=False)

    await _handle_card_update(ModerationCardUpdate(action="approved", trigger_id=10, actor="mod", via_admin=True))

    edits = _edits(bot)
    assert set(edits) == {1, 2}
    status = "<hr><p>✅ Одобрено <b>mod</b> в админке</p>"

    plain = edits[1][0]
    assert plain["chat_id"] == CHANNEL
    assert plain["rich_message"].html == f"<p>card 1</p>{status}"
    assert plain["rich_message"].media is None
    assert plain.get("reply_markup") is None

    with_media = edits[2][0]["rich_message"]
    assert with_media.html == f'<img src="tg://photo?id=m0"><p>card 2</p>{status}'
    assert isinstance(with_media.media[0].media, InputMediaPhoto)
    assert with_media.media[0].media.media == "PHOTO1"

    cards = await _by_message(db_session)
    assert cards[1].is_open is False
    assert cards[1].final_status == "✅ Одобрено <b>mod</b> в админке"
    assert cards[2].is_open is False
    assert cards[3].is_open is True


async def test_chat_decision_closes_trigger_and_watch_cards(db_session, bot):
    await _add(db_session, 1)
    await _add(db_session, 2, trigger_id=11)
    await _add(db_session, 3, kind=ModerationCardKind.CHAT_WATCH, trigger_id=None)
    await _add(db_session, 4, chat_id=-100901)

    await _handle_card_update(ModerationCardUpdate(action="chat_banned", chat_id=CHAT, actor="mod"))

    assert set(_edits(bot)) == {1, 2, 3}
    cards = await _by_message(db_session)
    assert [cards[i].is_open for i in (1, 2, 3, 4)] == [False, False, False, True]


async def test_watch_cleared_closes_only_watch_card(db_session, bot):
    await _add(db_session, 1)
    await _add(db_session, 2, kind=ModerationCardKind.CHAT_WATCH, trigger_id=None)
    await _add(db_session, 3, kind=ModerationCardKind.CHAT_WATCH, trigger_id=None, chat_id=-100901)

    await _handle_card_update(ModerationCardUpdate(action="watch_cleared", chat_id=CHAT, actor="mod"))

    assert set(_edits(bot)) == {2}
    cards = await _by_message(db_session)
    assert [cards[i].is_open for i in (1, 2, 3)] == [True, False, True]


async def test_media_edit_failure_falls_back_without_media(db_session, bot):
    await _add(db_session, 1, media_file_id="PHOTO1", media_type="photo")
    bot.edit_message_text.side_effect = [Exception("media boom"), None]

    await _handle_card_update(ModerationCardUpdate(action="deleted_in_chat", trigger_id=10))

    [first, second] = _edits(bot)[1]
    assert first["rich_message"].media is not None
    assert second["rich_message"].media is None
    assert second["rich_message"].html == "<p>card 1</p><hr><p>🗑 Триггер удалён в чате</p>"
    assert (await _by_message(db_session))[1].is_open is False


@pytest.mark.parametrize("error", ["message to edit not found", "message is not modified: same content"])
async def test_gone_or_unchanged_message_counts_as_done(db_session, bot, error):
    await _add(db_session, 1)
    bot.edit_message_text.side_effect = _bad_request(error)

    await _handle_card_update(ModerationCardUpdate(action="deleted_in_chat", trigger_id=10))

    assert bot.edit_message_text.await_count == 1
    assert (await _by_message(db_session))[1].is_open is False


async def test_other_edit_errors_leave_card_open(db_session, bot):
    await _add(db_session, 1)
    await _add(db_session, 2)
    bot.edit_message_text.side_effect = [_bad_request("chat not found"), None]

    await _handle_card_update(ModerationCardUpdate(action="deleted_in_chat", trigger_id=10))

    cards = await _by_message(db_session)
    assert cards[1].is_open is True
    assert cards[1].final_status is None
    assert cards[2].is_open is False


async def test_retry_after_waits_and_retries(db_session, bot):
    await _add(db_session, 1)
    bot.edit_message_text.side_effect = [TelegramRetryAfter(method=MagicMock(), message="flood", retry_after=3), None]

    with patch("app.bot.handlers.moderation.asyncio.sleep", AsyncMock()) as sleep:
        await _handle_card_update(ModerationCardUpdate(action="deleted_in_chat", trigger_id=10))

    sleep.assert_awaited_once_with(3)
    assert bot.edit_message_text.await_count == 2
    assert (await _by_message(db_session))[1].is_open is False


async def test_repeated_retry_after_nacks_and_reopens_unedited_cards(db_session, bot):
    await _add(db_session, 1)
    await _add(db_session, 2)
    flood = TelegramRetryAfter(method=MagicMock(), message="flood", retry_after=1)
    bot.edit_message_text.side_effect = [None, flood, flood]

    with (
        patch("app.bot.handlers.moderation.asyncio.sleep", AsyncMock()),
        pytest.raises(NackMessage),
    ):
        await _handle_card_update(ModerationCardUpdate(action="deleted_in_chat", trigger_id=10))

    cards = await _by_message(db_session)
    edited_first = bot.edit_message_text.await_args_list[0].kwargs["message_id"]
    other = 2 if edited_first == 1 else 1
    assert cards[edited_first].is_open is False
    assert cards[other].is_open is True


async def test_no_open_cards_is_noop(db_session, bot):
    await _handle_card_update(ModerationCardUpdate(action="chat_banned", chat_id=CHAT, actor="mod"))

    bot.edit_message_text.assert_not_awaited()
