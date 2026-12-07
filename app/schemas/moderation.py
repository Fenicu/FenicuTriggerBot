from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator


class TriggerModerationTask(BaseModel):
    trigger_id: int
    chat_id: int
    user_id: int | None = None
    text_content: str | None = None
    caption: str | None = None
    link_urls: list[str] = Field(default_factory=list)
    file_id: str | None = None
    file_type: Literal["photo", "video", "video_note", "animation", "document", "sticker", "voice", "audio"] | None = (
        None
    )
    silent: bool = False  # If True, don't send alerts to moderation channel (bulk remoderation)


class ModerationLLMResult(BaseModel):
    category: Literal["Drugs", "Porn", "Scam", "Violence", "PersonalData", "Safe"]
    confidence: float = Field(ge=0.0, le=1.0)
    reasoning: str

    @field_validator("confidence", mode="before")
    @classmethod
    def clamp_confidence(cls, v: float) -> float:
        """Ограничить confidence в диапазоне 0.0-1.0."""
        if isinstance(v, (int, float)):
            return max(0.0, min(1.0, float(v)))
        return v


class ChatWatchCardTask(BaseModel):
    """Задача отправить в канал модерации карточку чата, поставленного под наблюдение."""

    chat_id: int


class ModerationAlert(BaseModel):
    trigger_id: int
    chat_id: int
    category: Literal["Drugs", "Porn", "Scam", "Violence", "PersonalData", "Safe", "Error", "Watch"]
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    reasoning: str | None = None
    transcript: str | None = None
    redirect_chain: list[str] | None = None


CardUpdateAction = Literal["approved", "deleted", "deleted_in_chat", "requeued", "chat_banned", "watch_cleared"]
# Решения по чату: бан закрывает все карточки чата, снятие наблюдения — только карточку чата
CHAT_CARD_ACTIONS: frozenset[str] = frozenset({"chat_banned", "watch_cleared"})


class ModerationCardUpdate(BaseModel):
    """Решение, принятое вне кнопок карточки: открытые карточки нужно закрыть.

    trigger_id — карточки этого триггера; без него deleted_in_chat закрывает карточки
    всех триггеров чата (удалены все триггеры чата разом). chat_banned закрывает все
    карточки чата, watch_cleared — только карточки чата под наблюдением.
    """

    action: CardUpdateAction
    trigger_id: int | None = None
    chat_id: int | None = None
    actor: str | None = None
    via_admin: bool = False

    @model_validator(mode="after")
    def check_target(self) -> "ModerationCardUpdate":
        if self.trigger_id is None and self.chat_id is None:
            raise ValueError("trigger_id or chat_id is required")
        if self.action in CHAT_CARD_ACTIONS and self.chat_id is None:
            raise ValueError(f"chat_id is required for {self.action}")
        return self


class ModerationHistoryRead(BaseModel):
    """Схема для чтения записи истории модерации."""

    id: int
    trigger_id: int
    step: str
    details: dict | None = None
    actor_id: int | None = None
    created_at: str  # ISO format

    model_config = {"from_attributes": True}


class ModerationHistoryListResponse(BaseModel):
    """Ответ со списком истории модерации."""

    items: list[ModerationHistoryRead]
    current_step: str
