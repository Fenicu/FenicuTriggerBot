import json
import logging

from sqlalchemy import String, cast, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from app.core.valkey import valkey
from app.db.models.chat import BannedChat, Chat, ChatWatchStatus
from app.db.models.trigger import Trigger
from app.db.models.user_chat import UserChat
from app.schemas.moderation import ModerationCardUpdate
from app.services.moderation_card_service import publish_card_update

logger = logging.getLogger(__name__)

# Как часто активный чат всё же проходит через апсерт (и обновляет updated_at)
CHAT_SEEN_TTL = 300


async def get_chats(
    session: AsyncSession,
    page: int = 1,
    limit: int = 20,
    query: str | None = None,
    include_private: bool = False,
    sort_by: str = "created_at",
    sort_order: str = "desc",
    is_active: bool | None = None,
    is_trusted: bool | None = None,
    is_banned: bool | None = None,
    chat_type: str | None = None,
    is_watched: bool | None = None,
) -> tuple[list[tuple[Chat, BannedChat | None, int, int]], int]:
    """Получает список чатов с пагинацией и поиском."""
    triggers_count_subquery = (
        select(func.count(Trigger.id))
        .where(
            Trigger.chat_id == Chat.id,
            Trigger.is_deleted.is_(False),
        )
        .scalar_subquery()
    )

    users_count_subquery = (
        select(func.count(UserChat.user_id))
        .where(UserChat.chat_id == Chat.id)
        .where(UserChat.is_active.is_(True))
        .scalar_subquery()
    )

    stmt = select(Chat, BannedChat, triggers_count_subquery, users_count_subquery).outerjoin(
        BannedChat, Chat.id == BannedChat.chat_id
    )
    if query:
        stmt = stmt.where(
            cast(Chat.id, String).ilike(f"%{query}%")
            | Chat.title.ilike(f"%{query}%")
            | Chat.username.ilike(f"%{query}%")
        )

    if not include_private:
        stmt = stmt.where((Chat.type != "private") | (Chat.type.is_(None)))

    if is_active is not None:
        stmt = stmt.where(Chat.is_active == is_active)

    if is_trusted is not None:
        stmt = stmt.where(Chat.is_trusted == is_trusted)

    if is_banned is True:
        stmt = stmt.where(BannedChat.chat_id.isnot(None))
    elif is_banned is False:
        stmt = stmt.where(BannedChat.chat_id.is_(None))

    if chat_type:
        stmt = stmt.where(Chat.type == chat_type)

    if is_watched is True:
        stmt = stmt.where(Chat.watch_status == ChatWatchStatus.WATCHED)
    elif is_watched is False:
        stmt = stmt.where(Chat.watch_status.is_distinct_from(ChatWatchStatus.WATCHED))

    count_stmt = select(func.count()).select_from(stmt.subquery())
    total = await session.scalar(count_stmt) or 0

    if sort_by == "users_count":
        sort_column = users_count_subquery
    elif sort_by == "triggers_count":
        sort_column = triggers_count_subquery
    else:
        sort_column = getattr(Chat, sort_by, Chat.created_at)

    # Chat.id.desc() -- tie-breaker: без него строки с равным sort_column
    # (например, одинаковым triggers_count) отдаются в неопределённом порядке,
    # и пагинация ("Load More") дублирует/пропускает записи.
    # nullslast() -- чаты без значения в сортируемой колонке (например, без username)
    # не должны оказываться первыми при sort_order=desc.
    if sort_order == "asc":
        stmt = stmt.order_by(sort_column.asc().nullslast(), Chat.id.desc())
    else:
        stmt = stmt.order_by(sort_column.desc().nullslast(), Chat.id.desc())

    stmt = stmt.offset((page - 1) * limit).limit(limit)
    result = await session.execute(stmt)
    return result.all(), total


async def get_chat_with_ban_status(session: AsyncSession, chat_id: int) -> tuple[Chat | None, BannedChat | None]:
    """Получает чат и статус бана."""
    stmt = select(Chat, BannedChat).outerjoin(BannedChat, Chat.id == BannedChat.chat_id).where(Chat.id == chat_id)
    result = await session.execute(stmt)
    return result.first() or (None, None)


async def ban_chat(
    session: AsyncSession, chat_id: int, reason: str, *, actor: str | None = None, via_admin: bool = False
) -> BannedChat:
    """Банит чат и закрывает открытые карточки модерации чата."""
    banned_chat = await session.get(BannedChat, chat_id)
    if not banned_chat:
        banned_chat = BannedChat(chat_id=chat_id, reason=reason)
        session.add(banned_chat)
        await session.commit()
        await session.refresh(banned_chat)
    await publish_card_update(
        ModerationCardUpdate(action="chat_banned", chat_id=chat_id, actor=actor, via_admin=via_admin)
    )
    return banned_chat


async def unban_chat(session: AsyncSession, chat_id: int) -> None:
    """Разбанивает чат."""
    banned_chat = await session.get(BannedChat, chat_id)
    if banned_chat:
        await session.delete(banned_chat)
        await session.commit()


def _chat_seen_key(chat_id: int) -> str:
    return f"chat_seen:{chat_id}"


async def _seen_signature(chat_id: int) -> str | None:
    try:
        return await valkey.get(_chat_seen_key(chat_id))
    except Exception as e:
        logger.warning("Chat seen cache read failed: %s", e)
        return None


async def _remember_signature(chat_id: int, signature: str) -> None:
    try:
        await valkey.set(_chat_seen_key(chat_id), signature, ex=CHAT_SEEN_TTL)
    except Exception as e:
        logger.warning("Chat seen cache write failed: %s", e)


async def get_or_create_chat(
    session: AsyncSession,
    chat_id: int,
    title: str | None = None,
    username: str | None = None,
    type: str | None = None,
    description: str | None = None,
    invite_link: str | None = None,
    photo_id: str | None = None,
    is_active: bool | None = None,
    full_info: bool = False,
) -> Chat:
    """Получить чат по ID или создать, если он не существует. Обновляет данные.

    description/invite_link/photo_id приходят только в полной карточке чата (getChat):
    в обычных апдейтах их нет, поэтому None не затирает сохранённое значение.
    full_info=True -- данные из getChat, отсутствующее поле означает, что его убрали.
    """
    extras = {"description": description, "invite_link": invite_link, "photo_id": photo_id}
    if not full_info:
        extras = {key: value for key, value in extras.items() if value is not None}

    # Апсерт на каждом апдейте не нужен: пока title/username/type те же, чат просто читается
    signature = json.dumps([title, username, type])
    if is_active is None and not extras and await _seen_signature(chat_id) == signature:
        chat = await session.get(Chat, chat_id)
        if chat is not None:
            return chat

    values = {"id": chat_id, "title": title, "username": username, "type": type, **extras}
    set_ = {"title": title, "username": username, "type": type, **extras, "updated_at": func.now()}
    if is_active is not None:
        values["is_active"] = is_active
        set_["is_active"] = is_active

    stmt = (
        insert(Chat)
        .values(**values)
        .on_conflict_do_update(
            index_elements=[Chat.id],
            set_=set_,
        )
        .returning(Chat)
        # Строка могла уже попасть в identity map сессии -- берём свежие значения из RETURNING
        .execution_options(populate_existing=True)
    )
    result = await session.execute(stmt)
    await session.commit()
    chat = result.scalar_one()

    await _remember_signature(chat_id, signature)
    return chat


async def update_chat_settings(session: AsyncSession, chat_id: int, **kwargs) -> Chat:
    """Обновить настройки чата.

    Ручное изменение is_trusted (API/вебапп) сбрасывает trust_auto_granted -- иначе флаг
    "выдано автоматикой" переживает ручной toggle, и первый же flagged-исход снимет уже
    ЧЕЛОВЕЧЕСКОЕ доверие вопреки семантике "ручное автоматика не трогает" (см. defect #5 ревью).
    """
    chat = await session.get(Chat, chat_id)
    if not chat:
        chat = Chat(id=chat_id)
        session.add(chat)

    if "is_trusted" in kwargs and "trust_auto_granted" not in kwargs:
        kwargs["trust_auto_granted"] = False

    for key, value in kwargs.items():
        if hasattr(chat, key):
            setattr(chat, key, value)
    await session.commit()
    await session.refresh(chat)
    return chat


async def update_chat_settings_specific(
    session: AsyncSession,
    chat_id: int,
    timezone: str | None = None,
    module_triggers: bool | None = None,
    module_moderation: bool | None = None,
) -> Chat:
    """Обновить специфические настройки чата: timezone, module_triggers, module_moderation."""
    kwargs = {}
    if timezone is not None:
        kwargs["timezone"] = timezone
    if module_triggers is not None:
        kwargs["module_triggers"] = module_triggers
    if module_moderation is not None:
        kwargs["module_moderation"] = module_moderation
    return await update_chat_settings(session, chat_id, **kwargs)


async def update_language(session: AsyncSession, chat_id: int, language_code: str) -> Chat:
    """Обновить язык чата."""
    return await update_chat_settings(session, chat_id, language_code=language_code)


async def get_chat_users(
    session: AsyncSession,
    chat_id: int,
    page: int = 1,
    limit: int = 20,
) -> tuple[list[UserChat], int]:
    """Получает список пользователей чата."""
    stmt = select(UserChat).options(joinedload(UserChat.user)).where(UserChat.chat_id == chat_id)

    count_stmt = select(func.count()).select_from(stmt.subquery())
    total = await session.scalar(count_stmt) or 0

    # UserChat.user_id.desc() -- tie-breaker: у UserChat составной PK (user_id, chat_id),
    # без него строки с равным updated_at отдаются в неопределённом порядке.
    stmt = stmt.offset((page - 1) * limit).limit(limit).order_by(UserChat.updated_at.desc(), UserChat.user_id.desc())
    result = await session.execute(stmt)
    chat_users = result.scalars().all()

    return chat_users, total
