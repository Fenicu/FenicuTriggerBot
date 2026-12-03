from datetime import datetime
from enum import StrEnum
from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, Boolean, DateTime, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.models.base import Base

if TYPE_CHECKING:
    from app.db.models.user_chat import UserChat


class ChatWatchStatus(StrEnum):
    """Наблюдение за чатом: NULL — не под наблюдением."""

    WATCHED = "watched"
    # Модератор снял наблюдение: автоматически чат больше не ставится
    CLEARED = "cleared"


class Chat(Base):
    """Модель чата."""

    __tablename__ = "chats"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    title: Mapped[str | None] = mapped_column(String, nullable=True)
    username: Mapped[str | None] = mapped_column(String, nullable=True)
    type: Mapped[str | None] = mapped_column(String, nullable=True)
    description: Mapped[str | None] = mapped_column(String, nullable=True)
    invite_link: Mapped[str | None] = mapped_column(String, nullable=True)
    photo_id: Mapped[str | None] = mapped_column(String, nullable=True)

    admins_only_add: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    language_code: Mapped[str] = mapped_column(String(10), default="ru", server_default="ru", nullable=False)
    warn_limit: Mapped[int] = mapped_column(Integer, default=3, server_default="3", nullable=False)
    warn_punishment: Mapped[str] = mapped_column(String(10), default="ban", server_default="ban", nullable=False)
    warn_duration: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    is_trusted: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    moderation_safe_streak: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    moderation_false_positive_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    trust_auto_granted: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false", nullable=False)
    captcha_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    captcha_type: Mapped[str] = mapped_column(String, default="emoji", server_default="emoji", nullable=False)
    captcha_timeout: Mapped[int] = mapped_column(Integer, default=300, server_default="300", nullable=False)
    captcha_max_attempts: Mapped[int] = mapped_column(Integer, default=3, server_default="3", nullable=False)
    captcha_ban_duration: Mapped[int] = mapped_column(Integer, default=259200, server_default="259200", nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    timezone: Mapped[str] = mapped_column(String, default="UTC", server_default="UTC")
    module_triggers: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    module_moderation: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    gban_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")

    welcome_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    welcome_message: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    autodelete_settings: Mapped[dict | None] = mapped_column(JSONB, nullable=True, default=dict)

    tags_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    tags_preset: Mapped[str] = mapped_column(String(20), default="neutral", server_default="neutral")
    tags_custom: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    tags_weight_reactions: Mapped[int] = mapped_column(Integer, default=3, server_default="3")
    tags_weight_replies: Mapped[int] = mapped_column(Integer, default=2, server_default="2")
    tags_weight_messages: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    tags_thresholds: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    tags_daily_message_limit: Mapped[int] = mapped_column(Integer, default=50, server_default="50")
    tags_daily_reaction_limit: Mapped[int] = mapped_column(Integer, default=3, server_default="3")
    settings_locked_sections: Mapped[list | None] = mapped_column(JSONB, nullable=True)

    watch_status: Mapped[str | None] = mapped_column(String(10), nullable=True)
    watch_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    watched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    users: Mapped[list["UserChat"]] = relationship("UserChat", back_populates="chat")

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    def __repr__(self) -> str:
        return f"<Chat(id={self.id}, title={self.title}, type={self.type})>"


class BannedChat(Base):
    """Забаненный чат."""

    __tablename__ = "banned_chats"

    chat_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    reason: Mapped[str] = mapped_column(String, nullable=False)
    banned_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    def __repr__(self) -> str:
        return f"<BannedChat(chat_id={self.chat_id}, reason='{self.reason}')>"
