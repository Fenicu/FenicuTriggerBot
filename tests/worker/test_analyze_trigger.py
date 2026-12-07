"""Tests for analyze_trigger — голосовые и кружки без распознавания речи, bypass, redirect_chain.

Мок-уровень (как test_skip_guard.py), без реального DB: patch'им process_media,
moderate, handle_moderation_result и session на уровне app.worker.main.
"""

import pytest
from unittest.mock import AsyncMock, MagicMock, patch

from app.db.models.moderation_history import ModerationStep
from app.db.models.trigger import ModerationStatus
from app.schemas.moderation import TriggerModerationTask
from app.services.trigger_service import build_moderation_task
from app.worker.main import analyze_trigger
from app.worker.service import MediaResult
from tests.factories import create_chat, create_trigger


def _make_task(
    trigger_id: int = 1,
    chat_id: int = -100500,
    file_id: str | None = "file123",
    file_type: str | None = "voice",
    text_content: str | None = None,
    caption: str | None = None,
) -> TriggerModerationTask:
    return TriggerModerationTask(
        trigger_id=trigger_id,
        chat_id=chat_id,
        text_content=text_content,
        caption=caption,
        file_id=file_id,
        file_type=file_type,
        silent=False,
    )


@pytest.fixture
def msg():
    m = AsyncMock()
    m.ack = AsyncMock()
    m.nack = AsyncMock()
    return m


def _mock_session_cls_with(mock_trigger):
    mock_session = AsyncMock()
    mock_session.get = AsyncMock(return_value=mock_trigger)
    mock_session.commit = AsyncMock()
    mock_session.__aenter__ = AsyncMock(return_value=mock_session)
    mock_session.__aexit__ = AsyncMock(return_value=False)
    return mock_session


@pytest.mark.parametrize("file_type", ["voice", "audio"])
async def test_speech_media_with_caption_moderated_without_transcript(msg, file_type):
    """Голосовое/аудио с подписью: moderate() получает только подпись, шага TRANSCRIBED нет."""
    task = _make_task(file_type=file_type, caption="голосовое")
    mock_result = MagicMock(category="Safe", confidence=0.9, reasoning="ok")

    with (
        patch("app.worker.main.set_processing_status", new_callable=AsyncMock),
        patch("app.worker.main.clear_processing_status", new_callable=AsyncMock),
        patch("app.worker.main.moderation_skip_reason", new_callable=AsyncMock, return_value=None),
        patch("app.worker.main.process_media", new_callable=AsyncMock, return_value=MediaResult(image=None)),
        patch("app.worker.main.build_link_context", new_callable=AsyncMock, return_value=("", [])),
        patch("app.worker.main.moderate", new_callable=AsyncMock, return_value=mock_result) as mock_moderate,
        patch("app.worker.main.add_history_step", new_callable=AsyncMock) as mock_history,
        patch("app.worker.main.handle_moderation_result", new_callable=AsyncMock) as mock_handle,
        patch("app.worker.main.valkey") as mock_valkey,
        patch("app.worker.main.async_session") as mock_session_cls,
    ):
        mock_valkey.hincrby = AsyncMock()
        mock_session_cls.return_value = _mock_session_cls_with(MagicMock())

        await analyze_trigger(task, msg)

    mock_moderate.assert_called_once()
    assert "transcript" not in mock_moderate.call_args.kwargs
    assert mock_moderate.call_args.kwargs["caption"] == "голосовое"
    assert "transcript" not in mock_handle.call_args.kwargs
    steps = [c.args[2] for c in mock_history.call_args_list]
    assert ModerationStep.TRANSCRIBED not in steps
    msg.ack.assert_called_once()


async def test_audio_title_goes_to_model_instead_of_bypass(msg, db_session):
    """Название и исполнитель аудио — это текст: реклама в них должна дойти до модели."""
    chat = await create_chat(db_session)
    trigger = await create_trigger(
        db_session,
        chat.id,
        content={
            "audio": {
                "file_id": "file123",
                "title": "Купи клад в телеге",
                "performer": "Shop",
                "file_name": "promo.mp3",
            }
        },
        moderation_status=ModerationStatus.PENDING,
    )
    await db_session.commit()
    task = build_moderation_task(trigger, user_id=trigger.created_by)
    assert "Купи клад в телеге" in (task.text_content or "")
    assert "Shop" in (task.text_content or "")

    session_context = MagicMock()
    session_context.__aenter__ = AsyncMock(return_value=db_session)
    session_context.__aexit__ = AsyncMock(return_value=False)

    with (
        patch("app.worker.main.build_link_context", new_callable=AsyncMock, return_value=("", [])),
        patch(
            "app.worker.main.moderate",
            new_callable=AsyncMock,
            return_value=MagicMock(category="Safe", confidence=0.9, reasoning="ok"),
        ) as mock_moderate,
        patch("app.worker.main.handle_moderation_result", new_callable=AsyncMock),
        patch("app.worker.main.valkey", AsyncMock()),
        patch("app.worker.main.async_session", return_value=session_context),
    ):
        await analyze_trigger(task, msg)

    mock_moderate.assert_called_once()
    assert "Купи клад в телеге" in mock_moderate.call_args.kwargs["text"]
    msg.ack.assert_called_once()


@pytest.mark.parametrize("file_type", ["voice", "audio"])
@pytest.mark.parametrize("caption", [None, " \n "], ids=["no_caption", "blank_caption"])
async def test_speech_media_without_content_bypasses_ai(msg, db_session, file_type, caption):
    """Голосовое/аудио без подписи: Safe без вызова LLM и без роста стрика доверия."""
    chat = await create_chat(db_session)
    trigger = await create_trigger(
        db_session,
        chat.id,
        content={file_type: {"file_id": "file123"}},
        moderation_status=ModerationStatus.PENDING,
    )
    await db_session.commit()
    task = _make_task(trigger_id=trigger.id, chat_id=chat.id, file_type=file_type, caption=caption)

    session_context = MagicMock()
    session_context.__aenter__ = AsyncMock(return_value=db_session)
    session_context.__aexit__ = AsyncMock(return_value=False)

    with (
        patch("app.worker.main.build_link_context", new_callable=AsyncMock, return_value=("", [])),
        patch("app.worker.main.moderate", new_callable=AsyncMock) as mock_moderate,
        patch("app.worker.main.valkey", AsyncMock()),
        patch("app.worker.main.async_session", return_value=session_context),
    ):
        await analyze_trigger(task, msg)

    mock_moderate.assert_not_called()
    await db_session.refresh(trigger)
    await db_session.refresh(chat)
    assert trigger.moderation_status == ModerationStatus.SAFE
    assert trigger.moderation_category == "Safe"
    assert trigger.moderation_confidence == 1.0
    assert trigger.moderation_reason == "Голосовые и аудио не модерируются: распознавания речи нет."
    assert chat.moderation_safe_streak == 0
    msg.ack.assert_called_once()


@pytest.mark.parametrize("file_type", ["voice", "audio"])
@pytest.mark.parametrize(
    "content",
    [{"caption": "@someshop"}, {"text_content": "@someshop"}, {"link_urls": ["https://example.invalid"]}],
    ids=["caption", "text", "link_urls"],
)
async def test_speech_media_with_content_emptied_before_llm_flags_ai_error(msg, file_type, content):
    """Голосовое с одним @username или ссылкой, от которых модели ничего не осталось: не Safe.

    «Голосовое + @магазин» -- типичная реклама наркошопа, её должны увидеть модераторы.
    """
    link_urls = content.get("link_urls", [])
    task = _make_task(file_type=file_type, caption=content.get("caption"), text_content=content.get("text_content"))
    task.link_urls = link_urls

    with (
        patch("app.worker.main.set_processing_status", new_callable=AsyncMock),
        patch("app.worker.main.moderation_skip_reason", new_callable=AsyncMock, return_value=None),
        patch("app.worker.main.process_media", new_callable=AsyncMock, return_value=MediaResult(image=None)),
        patch("app.worker.main.build_link_context", new_callable=AsyncMock, return_value=("", [])),
        patch("app.worker.main.moderate", new_callable=AsyncMock) as mock_moderate,
        patch("app.worker.main.add_history_step", new_callable=AsyncMock),
        patch("app.worker.main.handle_moderation_result", new_callable=AsyncMock) as mock_handle,
        patch("app.worker.main.valkey") as mock_valkey,
        patch("app.worker.main.async_session") as mock_session_cls,
    ):
        mock_valkey.hincrby = AsyncMock()
        mock_session_cls.return_value = _mock_session_cls_with(MagicMock())

        await analyze_trigger(task, msg)

    mock_moderate.assert_not_called()
    mock_handle.assert_called_once()
    assert mock_handle.call_args.args[2] is None
    assert mock_handle.call_args.kwargs["llm_used"] is False
    msg.ack.assert_called_once()


async def test_bypass_without_media_keeps_safe(msg):
    """Без медиа и текста модерировать нечего — прежний bypass Safe сохраняется."""
    task = _make_task(file_id=None, file_type=None, text_content=None, caption=None)

    with (
        patch("app.worker.main.set_processing_status", new_callable=AsyncMock),
        patch("app.worker.main.moderation_skip_reason", new_callable=AsyncMock, return_value=None),
        patch("app.worker.main.build_link_context", new_callable=AsyncMock, return_value=("", [])),
        patch("app.worker.main.moderate", new_callable=AsyncMock) as mock_moderate,
        patch("app.worker.main.add_history_step", new_callable=AsyncMock),
        patch("app.worker.main.handle_moderation_result", new_callable=AsyncMock) as mock_handle,
        patch("app.worker.main.valkey") as mock_valkey,
        patch("app.worker.main.async_session") as mock_session_cls,
    ):
        mock_valkey.hincrby = AsyncMock()
        mock_session_cls.return_value = _mock_session_cls_with(MagicMock())

        await analyze_trigger(task, msg)

    mock_moderate.assert_not_called()
    assert mock_handle.call_args.args[2].category == "Safe"
    msg.ack.assert_called_once()


@pytest.mark.parametrize("file_type", ["document", "sticker"])
async def test_media_without_image_and_text_flags_ai_error(msg, file_type):
    """Документ/TGS без подписи не получает картинку — FLAGGED (AI Error), не Safe."""
    task = _make_task(file_type=file_type, text_content=None, caption=None)

    with (
        patch("app.worker.main.set_processing_status", new_callable=AsyncMock),
        patch("app.worker.main.moderation_skip_reason", new_callable=AsyncMock, return_value=None),
        patch("app.worker.main.process_media", new_callable=AsyncMock, return_value=MediaResult(image=None)),
        patch("app.worker.main.build_link_context", new_callable=AsyncMock, return_value=("", [])),
        patch("app.worker.main.moderate", new_callable=AsyncMock) as mock_moderate,
        patch("app.worker.main.add_history_step", new_callable=AsyncMock),
        patch("app.worker.main.handle_moderation_result", new_callable=AsyncMock) as mock_handle,
        patch("app.worker.main.valkey") as mock_valkey,
        patch("app.worker.main.async_session") as mock_session_cls,
    ):
        mock_valkey.hincrby = AsyncMock()
        mock_session_cls.return_value = _mock_session_cls_with(MagicMock())

        await analyze_trigger(task, msg)

    mock_moderate.assert_not_called()
    assert mock_handle.call_args.args[2] is None
    assert mock_handle.call_args.kwargs["llm_used"] is False
    msg.ack.assert_called_once()


async def test_redirect_chain_passed_to_handle_moderation_result(msg):
    """build_link_context вернул цепочку редиректа — она прокидывается в handle_moderation_result."""
    task = _make_task(file_id=None, file_type=None, text_content="see https://short.link/x")
    mock_result = MagicMock(category="Scam", confidence=0.9, reasoning="casino redirect")

    chain = ["https://short.link/x", "https://casino.example/reg"]

    with (
        patch("app.worker.main.set_processing_status", new_callable=AsyncMock),
        patch("app.worker.main.clear_processing_status", new_callable=AsyncMock),
        patch("app.worker.main.moderation_skip_reason", new_callable=AsyncMock, return_value=None),
        patch("app.worker.main.build_link_context", new_callable=AsyncMock, return_value=("Link ...", [chain])),
        patch("app.worker.main.moderate", new_callable=AsyncMock, return_value=mock_result),
        patch("app.worker.main.add_history_step", new_callable=AsyncMock),
        patch("app.worker.main.handle_moderation_result", new_callable=AsyncMock) as mock_handle,
        patch("app.worker.main.valkey") as mock_valkey,
        patch("app.worker.main.async_session") as mock_session_cls,
    ):
        mock_valkey.hincrby = AsyncMock()
        mock_session_cls.return_value = _mock_session_cls_with(MagicMock())

        await analyze_trigger(task, msg)

    mock_handle.assert_called_once()
    assert mock_handle.call_args.kwargs["redirect_chain"] == chain


async def test_bypass_passes_llm_used_false_to_handle_moderation_result(msg):
    """Bypass (нет содержимого для LLM) -- handle_moderation_result получает llm_used=False.

    Иначе bypass-исход накручивает стрик доверия чата бесплатно (см. defect #1 ревью).
    """
    task = _make_task(file_type="voice", text_content=None, caption=None)

    with (
        patch("app.worker.main.set_processing_status", new_callable=AsyncMock),
        patch("app.worker.main.clear_processing_status", new_callable=AsyncMock),
        patch("app.worker.main.moderation_skip_reason", new_callable=AsyncMock, return_value=None),
        patch(
            "app.worker.main.process_media",
            new_callable=AsyncMock,
            return_value=MediaResult(image=None),
        ),
        patch("app.worker.main.build_link_context", new_callable=AsyncMock, return_value=("", [])),
        patch("app.worker.main.moderate", new_callable=AsyncMock) as mock_moderate,
        patch("app.worker.main.add_history_step", new_callable=AsyncMock),
        patch("app.worker.main.handle_moderation_result", new_callable=AsyncMock) as mock_handle,
        patch("app.worker.main.valkey") as mock_valkey,
        patch("app.worker.main.async_session") as mock_session_cls,
    ):
        mock_valkey.hincrby = AsyncMock()
        mock_session_cls.return_value = _mock_session_cls_with(MagicMock())

        await analyze_trigger(task, msg)

    mock_moderate.assert_not_called()
    mock_handle.assert_called_once()
    assert mock_handle.call_args.kwargs["llm_used"] is False


async def test_normal_path_passes_llm_used_true_to_handle_moderation_result(msg):
    """Обычный путь (moderate() реально вызван) -- handle_moderation_result получает llm_used=True."""
    task = _make_task()
    mock_result = MagicMock(category="Safe", confidence=0.9, reasoning="ok")

    with (
        patch("app.worker.main.set_processing_status", new_callable=AsyncMock),
        patch("app.worker.main.clear_processing_status", new_callable=AsyncMock),
        patch("app.worker.main.moderation_skip_reason", new_callable=AsyncMock, return_value=None),
        patch(
            "app.worker.main.process_media",
            new_callable=AsyncMock,
            return_value=MediaResult(image=b"\xff\xd8\xff"),
        ),
        patch("app.worker.main.moderate", new_callable=AsyncMock, return_value=mock_result) as mock_moderate,
        patch("app.worker.main.add_history_step", new_callable=AsyncMock),
        patch("app.worker.main.handle_moderation_result", new_callable=AsyncMock) as mock_handle,
        patch("app.worker.main.valkey") as mock_valkey,
        patch("app.worker.main.async_session") as mock_session_cls,
    ):
        mock_valkey.hincrby = AsyncMock()
        mock_session_cls.return_value = _mock_session_cls_with(MagicMock())

        await analyze_trigger(task, msg)

    mock_moderate.assert_called_once()
    mock_handle.assert_called_once()
    assert mock_handle.call_args.kwargs["llm_used"] is True


async def test_no_redirect_chain_passes_none_to_handle_moderation_result(msg):
    """build_link_context не нашёл редиректов — handle_moderation_result получает redirect_chain=None."""
    task = _make_task(file_id=None, file_type=None, text_content="hello world")
    mock_result = MagicMock(category="Safe", confidence=0.9, reasoning="ok")

    with (
        patch("app.worker.main.set_processing_status", new_callable=AsyncMock),
        patch("app.worker.main.clear_processing_status", new_callable=AsyncMock),
        patch("app.worker.main.moderation_skip_reason", new_callable=AsyncMock, return_value=None),
        patch("app.worker.main.build_link_context", new_callable=AsyncMock, return_value=("", [])),
        patch("app.worker.main.moderate", new_callable=AsyncMock, return_value=mock_result),
        patch("app.worker.main.add_history_step", new_callable=AsyncMock),
        patch("app.worker.main.handle_moderation_result", new_callable=AsyncMock) as mock_handle,
        patch("app.worker.main.valkey") as mock_valkey,
        patch("app.worker.main.async_session") as mock_session_cls,
    ):
        mock_valkey.hincrby = AsyncMock()
        mock_session_cls.return_value = _mock_session_cls_with(MagicMock())

        await analyze_trigger(task, msg)

    mock_handle.assert_called_once()
    assert mock_handle.call_args.kwargs["redirect_chain"] is None
