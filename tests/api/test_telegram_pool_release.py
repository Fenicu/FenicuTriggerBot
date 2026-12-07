"""Эндпоинты админки не держат соединение БД во время походов в Telegram и S3."""

from collections.abc import Iterator
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import aiohttp
import pytest
from aiogram.exceptions import TelegramForbiddenError, TelegramNetworkError
from aiogram.types import Chat as TelegramChat
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.api.v1.endpoints.auth import create_auth_token
from app.db.models.chat import Chat
from app.db.models.user import User
from tests.factories import create_chat, create_trigger, create_user

CHATS = "app.api.v1.endpoints.chats"
USERS = "app.api.v1.endpoints.users"
WELCOME = "app.api.v1.endpoints.welcome"
MEDIA = "app.api.v1.endpoints.media"
JPEG = b"\xff\xd8\xfffakejpeg"

NETWORK_ERRORS = [
    TimeoutError(),
    aiohttp.SocketTimeoutError("Timeout on reading data from socket"),
    aiohttp.ClientConnectionError(),
]


async def _headers(db_session: AsyncSession) -> dict[str, str]:
    admin = await create_user(db_session, is_bot_moderator=True)
    await db_session.commit()
    return {"Authorization": f"Bearer {create_auth_token(admin.id)}"}


def _tg_chat(photo_id: str | None = "fresh_photo") -> SimpleNamespace:
    photo = SimpleNamespace(big_file_id=photo_id) if photo_id else None
    return SimpleNamespace(
        photo=photo, title="T", username=None, type="supergroup", description=None, invite_link=None
    )


async def _photo_url(db_session: AsyncSession, kind: str, *, photo_id: str | None) -> tuple[str, str]:
    """Создать строку под эндпоинт, вернуть (модуль эндпоинта, URL)."""
    if kind == "user":
        user = await create_user(db_session, photo_id=photo_id)
        await db_session.commit()
        return USERS, f"/api/v1/users/{user.id}/photo"
    chat = await create_chat(db_session, photo_id=photo_id)
    if kind == "chat":
        await db_session.commit()
        return CHATS, f"/api/v1/chats/{chat.id}/photo"
    trigger = await create_trigger(db_session, chat.id, content={"photo": [{"file_id": "trigger_photo"}]})
    await db_session.commit()
    return CHATS, f"/api/v1/chats/{chat.id}/triggers/{trigger.id}/image"


@contextmanager
def _external(module: str, engine: AsyncEngine, held: dict[str, int]) -> Iterator[SimpleNamespace]:
    """Подменить Telegram и S3: каждый вызов запоминает число занятых соединений пула."""

    def spy(name: str, result: object) -> AsyncMock:
        async def call(*_args: object, **_kwargs: object) -> object:
            held[name] = engine.pool.checkedout()
            return result

        return AsyncMock(side_effect=call)

    mocks = SimpleNamespace(
        get_chat=spy("get_chat", _tg_chat()),
        get_file=spy("storage.get_file", None),
        put_file=spy("storage.put_file", None),
        delete_file=spy("storage.delete_file", None),
        file_url=spy("get_telegram_file_url", "https://example.invalid/file.jpg"),
        download=spy("download_file", JPEG),
    )
    with (
        patch(f"{module}.bot", SimpleNamespace(get_chat=mocks.get_chat)),
        patch(
            f"{module}.storage",
            SimpleNamespace(get_file=mocks.get_file, put_file=mocks.put_file, delete_file=mocks.delete_file),
        ),
        patch(f"{module}.get_telegram_file_url", mocks.file_url),
        patch(f"{module}.download_file", mocks.download),
    ):
        yield mocks


@pytest.mark.parametrize("kind", ["chat", "user", "trigger"])
@pytest.mark.parametrize("failing", ["file_url", "download"])
@pytest.mark.parametrize("error", NETWORK_ERRORS, ids=lambda e: type(e).__name__)
async def test_photo_network_error_returns_404(
    api_client: AsyncClient, db_session: AsyncSession, _async_engine, kind, failing, error
):
    headers = await _headers(db_session)
    module, url = await _photo_url(db_session, kind, photo_id="stored_photo")

    with _external(module, _async_engine, {}) as mocks:
        getattr(mocks, failing).side_effect = error
        resp = await api_client.get(url, headers=headers)

    assert resp.status_code == 404
    mocks.put_file.assert_not_awaited()


@pytest.mark.parametrize("kind", ["chat", "user"])
async def test_photo_get_chat_network_error_returns_404(
    api_client: AsyncClient, db_session: AsyncSession, _async_engine, kind
):
    headers = await _headers(db_session)
    module, url = await _photo_url(db_session, kind, photo_id=None)

    with _external(module, _async_engine, {}) as mocks:
        mocks.get_chat.side_effect = TelegramNetworkError(method=None, message="Request timeout error")
        resp = await api_client.get(url, headers=headers)

    assert resp.status_code == 404
    assert resp.json()["detail"] == "Photo not found"


@pytest.mark.parametrize("kind", ["chat", "user", "trigger"])
async def test_photo_releases_connection_before_network(
    api_client: AsyncClient, db_session: AsyncSession, _async_engine, kind
):
    headers = await _headers(db_session)
    module, url = await _photo_url(db_session, kind, photo_id=None)
    held: dict[str, int] = {}

    with _external(module, _async_engine, held):
        resp = await api_client.get(url, headers=headers)

    assert resp.status_code == 200
    assert resp.content == JPEG
    expected = {"get_telegram_file_url", "download_file"}
    if kind != "trigger":
        expected |= {"get_chat", "storage.get_file", "storage.put_file"}
    assert held == dict.fromkeys(expected, 0)


@pytest.mark.parametrize(("kind", "model"), [("chat", Chat), ("user", User)])
async def test_photo_saves_fetched_photo_id(
    api_client: AsyncClient, db_session: AsyncSession, _async_engine, kind, model
):
    headers = await _headers(db_session)
    module, url = await _photo_url(db_session, kind, photo_id=None)
    row_id = int(url.split("/")[-2])

    with _external(module, _async_engine, {}):
        resp = await api_client.get(url, headers=headers)

    assert resp.status_code == 200
    assert await db_session.scalar(select(model.photo_id).where(model.id == row_id)) == "fresh_photo"


async def test_read_user_releases_connection_and_saves_photo(
    api_client: AsyncClient, db_session: AsyncSession, _async_engine
):
    headers = await _headers(db_session)
    user = await create_user(db_session, photo_id="old_photo")
    await db_session.commit()
    held: dict[str, int] = {}

    with _external(USERS, _async_engine, held):
        resp = await api_client.get(f"/api/v1/users/{user.id}", headers=headers)

    assert resp.status_code == 200
    assert resp.json()["photo_id"] == "fresh_photo"
    assert held == {"get_chat": 0, "storage.delete_file": 0}
    assert await db_session.scalar(select(User.photo_id).where(User.id == user.id)) == "fresh_photo"


async def test_read_chat_releases_connection(api_client: AsyncClient, db_session: AsyncSession, _async_engine):
    headers = await _headers(db_session)
    chat = await create_chat(db_session)
    await db_session.commit()
    held: dict[str, int] = {}

    with _external(CHATS, _async_engine, held):
        resp = await api_client.get(f"/api/v1/chats/{chat.id}", headers=headers)

    assert resp.status_code == 200
    assert held == {"get_chat": 0}


async def test_token_auth_releases_connection_before_get_chat_member(
    api_client: AsyncClient, db_session: AsyncSession, _async_engine
):
    """Bearer-ветка авторизации не держит соединение во время похода в Telegram."""
    user = await create_user(db_session)
    chat = await create_chat(db_session)
    await db_session.commit()
    headers = {"Authorization": f"Bearer {create_auth_token(user.id)}"}
    held: dict[str, int] = {}

    async def get_chat_member(*_args: object) -> SimpleNamespace:
        held["get_chat_member"] = _async_engine.pool.checkedout()
        return SimpleNamespace(status="administrator")

    with patch("app.api.deps.bot", SimpleNamespace(get_chat_member=get_chat_member)):
        resp = await api_client.get(f"/api/v1/chats/{chat.id}/full-settings", headers=headers)

    assert resp.status_code == 200
    assert held == {"get_chat_member": 0}


async def test_token_auth_releases_connection_before_media_get_file(
    api_client: AsyncClient, db_session: AsyncSession, _async_engine
):
    """Та же Bearer-ветка не держит соединение при скачивании медиа."""
    admin = await create_user(db_session, is_bot_moderator=True)
    await db_session.commit()
    headers = {"Authorization": f"Bearer {create_auth_token(admin.id)}"}
    held: dict[str, int] = {}

    async def get_file(_file_id: str) -> SimpleNamespace:
        held["get_file"] = _async_engine.pool.checkedout()
        return SimpleNamespace(file_size=1, file_path="p.jpg")

    with patch(f"{MEDIA}.bot", SimpleNamespace(get_file=get_file)):
        resp = await api_client.get("/api/v1/media/info", params={"file_id": "fid"}, headers=headers)

    assert resp.status_code == 200
    assert held == {"get_file": 0}


async def test_welcome_test_releases_connection_before_get_chat(
    api_client: AsyncClient, db_session: AsyncSession, _async_engine
):
    headers = await _headers(db_session)
    chat = await create_chat(db_session, welcome_enabled=True, welcome_message={"text": "hi"})
    await db_session.commit()
    held: dict[str, int] = {}

    async def get_chat(*_args: object) -> SimpleNamespace:
        held["get_chat"] = _async_engine.pool.checkedout()
        return _tg_chat()

    with (
        patch(f"{WELCOME}.bot", SimpleNamespace(get_chat=get_chat)),
        patch(f"{WELCOME}.send_welcome_message", AsyncMock(return_value=object())),
    ):
        resp = await api_client.post(f"/api/v1/chats/{chat.id}/welcome-test", headers=headers)

    assert resp.status_code == 200
    assert held == {"get_chat": 0}


async def test_welcome_test_still_deactivates_chat_when_bot_forbidden(
    api_client: AsyncClient, db_session: AsyncSession
):
    """После освобождения соединения изменения чата из send_welcome_message всё ещё сохраняются."""
    headers = await _headers(db_session)
    chat = await create_chat(db_session, welcome_enabled=True, welcome_message={"rich": True, "text": "hi"})
    await db_session.commit()
    forbidden = TelegramForbiddenError(method=None, message="bot was kicked")
    bot = SimpleNamespace(get_chat=AsyncMock(), send_rich_message=AsyncMock(side_effect=forbidden))
    bot.get_chat.return_value = TelegramChat(id=chat.id, type="supergroup", title="T")

    with patch(f"{WELCOME}.bot", bot):
        resp = await api_client.post(f"/api/v1/chats/{chat.id}/welcome-test", headers=headers)

    assert resp.status_code == 500
    assert await db_session.scalar(select(Chat.is_active).where(Chat.id == chat.id)) is False
