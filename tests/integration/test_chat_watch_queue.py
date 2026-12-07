"""Очередь карточек наблюдения: путь запроса не отправляет карточку сам."""

from unittest.mock import AsyncMock

from app.services import chat_watch_service


async def test_publish_chat_watch_card_uses_durable_queue(monkeypatch):
    broker = AsyncMock()
    monkeypatch.setattr(chat_watch_service, "broker", broker)

    await chat_watch_service.publish_chat_watch_card(555)

    broker.publish.assert_awaited_once()
    task, queue = broker.publish.await_args.args
    assert task.chat_id == 555
    assert queue == chat_watch_service.WATCH_CARDS_QUEUE
    assert broker.publish.await_args.kwargs == {"persist": True}
