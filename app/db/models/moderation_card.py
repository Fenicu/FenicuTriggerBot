from datetime import datetime
from enum import StrEnum

from sqlalchemy import BigInteger, Boolean, DateTime, Index, Integer, String, Text, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.models.base import Base


class ModerationCardKind(StrEnum):
    TRIGGER = "trigger"
    CHAT_WATCH = "chat_watch"


class ModerationCard(Base):
    """Карточка, отправленная в канал модерации.

    Bot API не отдаёт сообщение по id, поэтому для правки хранится исходный HTML
    (без медиа-фрагмента) и медиа, которое было встроено в карточку.
    """

    __tablename__ = "moderation_cards"
    __table_args__ = (
        Index("uq_moderation_cards_message", "channel_id", "message_id", unique=True),
        Index("ix_moderation_cards_open_trigger", "trigger_id", postgresql_where=text("is_open")),
        Index("ix_moderation_cards_open_chat", "chat_id", postgresql_where=text("is_open")),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    chat_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    trigger_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    channel_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    message_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    html: Mapped[str] = mapped_column(Text, nullable=False)
    media_file_id: Mapped[str | None] = mapped_column(String, nullable=True)
    media_type: Mapped[str | None] = mapped_column(String(16), nullable=True)
    is_open: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    final_status: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
