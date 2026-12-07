"""Страница «Наблюдение»: очередь чатов, поиск, шаблоны имён и backfill."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_admin
from app.core.database import get_db
from app.db.models.user import User
from app.db.models.watch_pattern import WatchNamePattern
from app.schemas.admin import PaginatedResponse, Pagination
from app.schemas.watch import (
    BackfillProgressResponse,
    CreateWatchPatternRequest,
    DryRunItem,
    DryRunRequest,
    DryRunResponse,
    PatternPreviewRequest,
    PatternPreviewResponse,
    PatternSample,
    UpdateWatchPatternRequest,
    WatchOffenderChatsResponse,
    WatchOffenderItem,
    WatchPatternItem,
    WatchPatternListResponse,
    WatchQueueItem,
    WatchSummaryResponse,
    WatchSuspiciousUserItem,
)
from app.services import watch_admin_service
from app.services.chat_watch_service import name_text
from app.services.moderation_card_service import actor_name
from app.services.watch_admin_service import QueueFilter
from app.services.watch_rules_service import (
    PatternError,
    can_edit_watch_rules,
    create_pattern,
    delete_pattern,
    list_patterns,
    update_pattern,
    validate_pattern,
)

router = APIRouter()

AdminDep = Annotated[User, Depends(get_current_admin)]
SessionDep = Annotated[AsyncSession, Depends(get_db)]


async def require_watch_editor(admin: AdminDep) -> User:
    if not can_edit_watch_rules(admin):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="No permission to edit watch rules")
    return admin


EditorDep = Annotated[User, Depends(require_watch_editor)]


def _pagination(page: int, limit: int, total: int) -> Pagination:
    return Pagination(page=page, limit=limit, total=total, total_pages=(total + limit - 1) // limit)


@router.get("/summary", response_model=WatchSummaryResponse)
async def get_summary(session: SessionDep, admin: AdminDep) -> WatchSummaryResponse:
    """Счётчики для фильтров, вкладок и значка в навигации."""
    summary = await watch_admin_service.get_summary(session)
    return WatchSummaryResponse(**summary.__dict__, can_edit_rules=can_edit_watch_rules(admin))


@router.get("/queue", response_model=PaginatedResponse[WatchQueueItem])
async def get_queue(
    session: SessionDep,
    admin: AdminDep,
    queue_filter: Annotated[QueueFilter, Query(alias="filter")] = "pending",
    page: int = Query(1, ge=1),
    limit: int = Query(20, ge=1, le=100),
) -> PaginatedResponse[WatchQueueItem]:
    """Чаты под наблюдением или снятые с него."""
    items, total = await watch_admin_service.get_queue(session, queue_filter, page, limit)
    return PaginatedResponse(
        items=[WatchQueueItem.model_validate(i) for i in items], pagination=_pagination(page, limit, total)
    )


@router.get("/offenders", response_model=PaginatedResponse[WatchOffenderItem])
async def get_offenders(
    session: SessionDep,
    admin: AdminDep,
    page: int = Query(1, ge=1),
    limit: int = Query(20, ge=1, le=100),
) -> PaginatedResponse[WatchOffenderItem]:
    """Рецидивисты: их забаненные чаты и чаты, где они активны сейчас."""
    items, total = await watch_admin_service.get_offenders(session, page, limit)
    return PaginatedResponse(
        items=[WatchOffenderItem.model_validate(i) for i in items], pagination=_pagination(page, limit, total)
    )


@router.post("/offenders/{user_id}/watch", response_model=WatchOffenderChatsResponse)
async def watch_offender_chats(user_id: int, session: SessionDep, admin: AdminDep) -> WatchOffenderChatsResponse:
    """Поставить на наблюдение все чаты рецидивиста, ещё не под наблюдением."""
    watched = await watch_admin_service.watch_offender_chats(session, user_id, admin)
    if watched is None:
        raise HTTPException(status_code=404, detail="User is not a repeat offender")
    return WatchOffenderChatsResponse(watched=watched)


@router.get("/suspicious-users", response_model=PaginatedResponse[WatchSuspiciousUserItem])
async def get_suspicious_users(
    session: SessionDep,
    admin: AdminDep,
    page: int = Query(1, ge=1),
    limit: int = Query(20, ge=1, le=100),
) -> PaginatedResponse[WatchSuspiciousUserItem]:
    """Пользователи с именем по шаблонам и чаты, с которыми они связаны."""
    items, total = await watch_admin_service.get_suspicious_users(session, page, limit)
    return PaginatedResponse(
        items=[WatchSuspiciousUserItem.model_validate(i) for i in items], pagination=_pagination(page, limit, total)
    )


# ── шаблоны ──────────────────────────────────────────────────────────────────


def _bad_pattern(error: PatternError) -> HTTPException:
    return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(error))


@router.get("/patterns", response_model=WatchPatternListResponse)
async def get_patterns(session: SessionDep, admin: AdminDep) -> WatchPatternListResponse:
    """Шаблоны имён с числом совпавших пользователей."""
    rows = await list_patterns(session)
    counts = await watch_admin_service.pattern_counts_cached(session, [r.pattern for r in rows])
    items = []
    for row, count in zip(rows, counts, strict=True):
        item = WatchPatternItem.model_validate(row)
        item.matched_users = count
        items.append(item)
    return WatchPatternListResponse(items=items, can_edit=can_edit_watch_rules(admin))


async def _pattern_item(session: AsyncSession, row: WatchNamePattern) -> WatchPatternItem:
    item = WatchPatternItem.model_validate(row)
    item.matched_users = (await watch_admin_service.pattern_counts_cached(session, [row.pattern]))[0]
    return item


@router.post("/patterns", response_model=WatchPatternItem, status_code=status.HTTP_201_CREATED)
async def add_pattern(request: CreateWatchPatternRequest, session: SessionDep, editor: EditorDep) -> WatchPatternItem:
    """Добавить шаблон имени."""
    try:
        row = await create_pattern(session, request.pattern, created_by=editor.id, is_enabled=request.is_enabled)
    except PatternError as e:
        raise _bad_pattern(e) from None
    return await _pattern_item(session, row)


@router.patch("/patterns/{pattern_id}", response_model=WatchPatternItem)
async def change_pattern(
    pattern_id: int, request: UpdateWatchPatternRequest, session: SessionDep, editor: EditorDep
) -> WatchPatternItem:
    """Изменить текст шаблона или включить/выключить его."""
    try:
        row = await update_pattern(session, pattern_id, pattern=request.pattern, is_enabled=request.is_enabled)
    except PatternError as e:
        raise _bad_pattern(e) from None
    if row is None:
        raise HTTPException(status_code=404, detail="Pattern not found")
    return await _pattern_item(session, row)


@router.delete("/patterns/{pattern_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_pattern(pattern_id: int, session: SessionDep, editor: EditorDep) -> Response:
    """Удалить шаблон."""
    if not await delete_pattern(session, pattern_id):
        raise HTTPException(status_code=404, detail="Pattern not found")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/patterns/preview", response_model=PatternPreviewResponse)
async def preview_pattern(
    request: PatternPreviewRequest, session: SessionDep, admin: AdminDep
) -> PatternPreviewResponse:
    """Что даст шаблон: сколько людей совпадёт и сколько чатов встанет под наблюдение."""
    try:
        pattern = await validate_pattern(session, request.pattern, exclude_id=request.exclude_id)
        await watch_admin_service.ensure_pattern_not_too_broad(session, pattern)
    except PatternError as e:
        raise _bad_pattern(e) from None
    preview = await watch_admin_service.preview_pattern(session, pattern)
    return PatternPreviewResponse(
        matched_users=preview.matched_users,
        samples=[
            PatternSample(
                user_id=u.id, name=name_text(u.first_name, u.last_name, None) or f"id {u.id}", username=u.username
            )
            for u in preview.samples
        ],
        new_chats=preview.new_chats,
    )


# ── backfill ─────────────────────────────────────────────────────────────────


@router.post("/backfill/dry-run", response_model=DryRunResponse)
async def backfill_dry_run(request: DryRunRequest, session: SessionDep, admin: AdminDep) -> DryRunResponse:
    """Пробный прогон по включённым шаблонам и черновику: ничего не меняет."""
    draft = None
    if request.pattern and request.pattern.strip():
        try:
            draft = await validate_pattern(session, request.pattern)
            await watch_admin_service.ensure_pattern_not_too_broad(session, draft)
        except PatternError as e:
            raise _bad_pattern(e) from None
    candidates = await watch_admin_service.dry_run(session, draft)
    shown = candidates[: watch_admin_service.DRY_RUN_MAX_ITEMS]
    return DryRunResponse(items=[DryRunItem.model_validate(c) for c in shown], total=len(candidates))


@router.post("/backfill/run", response_model=BackfillProgressResponse, status_code=status.HTTP_202_ACCEPTED)
async def backfill_run(session: SessionDep, editor: EditorDep) -> BackfillProgressResponse:
    """Поставить на наблюдение чаты по существующим данным (в фоне)."""
    await session.close()
    if not await watch_admin_service.start_backfill(actor_name(editor)):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Watch backfill is already running")
    return BackfillProgressResponse(**await watch_admin_service.get_backfill_progress())


@router.get("/backfill/progress", response_model=BackfillProgressResponse)
async def backfill_progress(admin: AdminDep) -> BackfillProgressResponse:
    """Прогресс фонового backfill."""
    return BackfillProgressResponse(**await watch_admin_service.get_backfill_progress())
