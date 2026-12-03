from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class WatchSummaryResponse(BaseModel):
    pending: int
    watched: int
    cleared: int
    offenders: int
    suspicious_users: int
    can_edit_rules: bool


class WatchQueueItem(BaseModel):
    chat_id: int
    title: str | None = None
    username: str | None = None
    photo_id: str | None = None
    watch_status: str | None = None
    watch_reason: str | None = None
    watched_at: datetime | None = None
    watched_by: str | None = None
    cleared_by: str | None = None
    cleared_at: datetime | None = None
    triggers_total: int
    triggers_new: int
    triggers_pending: int

    model_config = ConfigDict(from_attributes=True)


class WatchChatRef(BaseModel):
    chat_id: int
    title: str | None = None
    photo_id: str | None = None
    watch_status: str | None = None
    is_banned: bool = False
    triggers: int = 0
    is_member: bool = False

    model_config = ConfigDict(from_attributes=True)


class WatchOffenderItem(BaseModel):
    user_id: int
    first_name: str | None = None
    last_name: str | None = None
    username: str | None = None
    banned_chats: list[WatchChatRef]
    active_chats: list[WatchChatRef]
    watchable_chats: int

    model_config = ConfigDict(from_attributes=True)


class WatchSuspiciousUserItem(BaseModel):
    user_id: int
    first_name: str | None = None
    last_name: str | None = None
    username: str | None = None
    pattern: str | None = None
    chats: list[WatchChatRef]
    chats_total: int

    model_config = ConfigDict(from_attributes=True)


class WatchOffenderChatsResponse(BaseModel):
    watched: list[int]


class WatchPatternItem(BaseModel):
    id: int
    pattern: str
    is_enabled: bool
    created_by: int | None = None
    created_at: datetime
    matched_users: int = 0

    model_config = ConfigDict(from_attributes=True)


class WatchPatternListResponse(BaseModel):
    items: list[WatchPatternItem]
    can_edit: bool


class CreateWatchPatternRequest(BaseModel):
    pattern: str = Field(max_length=1000)
    is_enabled: bool = True


class UpdateWatchPatternRequest(BaseModel):
    pattern: str | None = Field(default=None, max_length=1000)
    is_enabled: bool | None = None


class PatternPreviewRequest(BaseModel):
    pattern: str = Field(max_length=1000)
    exclude_id: int | None = None


class PatternSample(BaseModel):
    user_id: int
    name: str
    username: str | None = None


class PatternPreviewResponse(BaseModel):
    matched_users: int
    samples: list[PatternSample]
    new_chats: int


class DryRunRequest(BaseModel):
    pattern: str | None = Field(default=None, max_length=1000)


class DryRunItem(BaseModel):
    chat_id: int
    title: str | None = None
    triggers: int
    reason: str

    model_config = ConfigDict(from_attributes=True)


class DryRunResponse(BaseModel):
    items: list[DryRunItem]
    total: int


class BackfillProgressResponse(BaseModel):
    status: str
    total: int = 0
    processed: int = 0
    watched: int = 0
    started_by: str | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
