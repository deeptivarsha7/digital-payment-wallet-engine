import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from nexora.core.database import get_db
from nexora.core.enums import ADMIN_ROLES, SupportCasePriority, SupportCaseStatus
from nexora.core.exceptions import AuthorizationError, NotFoundError, ValidationError
from nexora.core.pagination import decode_cursor, encode_cursor
from nexora.modules.audit.service import record_audit_log
from nexora.modules.auth.dependencies import AuthContext, get_current_auth, require_roles
from nexora.modules.ledger.models import LedgerTransaction
from nexora.modules.ledger.service import generate_reference
from nexora.modules.notification.models import Notification
from nexora.modules.support.models import SupportCase, SupportCaseNote
from nexora.modules.user.models import User

support_router = APIRouter(prefix="/support", tags=["Support Desk"])
admin_support_router = APIRouter(prefix="/admin/support", tags=["Admin Support Desk"])


class CreateSupportCaseBody(BaseModel):
    subject: str = Field(min_length=4, max_length=160)
    category: str = Field(default="GENERAL", min_length=2, max_length=48)
    priority: SupportCasePriority = SupportCasePriority.NORMAL
    transaction_id: uuid.UUID | None = None
    description: str = Field(min_length=5, max_length=2000)


class AddSupportNoteBody(BaseModel):
    body: str = Field(min_length=2, max_length=2000)


class AdminAddSupportNoteBody(BaseModel):
    body: str = Field(min_length=2, max_length=2000)
    is_internal: bool = False


class UpdateSupportCaseBody(BaseModel):
    status: SupportCaseStatus | None = None
    priority: SupportCasePriority | None = None
    assigned_to_user_id: uuid.UUID | None = None
    unassign: bool = False


def _serialize_note(note: SupportCaseNote, authors_map: dict[uuid.UUID, User]) -> dict[str, Any]:
    author = authors_map.get(note.author_user_id)
    return {
        "id": str(note.id),
        "case_id": str(note.case_id),
        "author_user_id": str(note.author_user_id),
        "author_name": author.full_name if author else "System",
        "author_role": note.author_role,
        "body": note.body,
        "is_internal": note.is_internal,
        "created_at": note.created_at.isoformat(),
    }


def _serialize_case(
    case: SupportCase,
    *,
    users_map: dict[uuid.UUID, User] | None = None,
    include_customer_details: bool = False,
) -> dict[str, Any]:
    umap = users_map or {}
    customer = umap.get(case.user_id)
    assignee = umap.get(case.assigned_to_user_id) if case.assigned_to_user_id else None
    payload: dict[str, Any] = {
        "id": str(case.id),
        "reference": case.reference,
        "user_id": str(case.user_id),
        "transaction_id": str(case.transaction_id) if case.transaction_id else None,
        "subject": case.subject,
        "category": case.category,
        "priority": case.priority,
        "status": case.status,
        "assigned_to_user_id": str(case.assigned_to_user_id) if case.assigned_to_user_id else None,
        "assignee_name": assignee.full_name if assignee else None,
        "created_at": case.created_at.isoformat(),
        "updated_at": case.updated_at.isoformat(),
        "resolved_at": case.resolved_at.isoformat() if case.resolved_at else None,
    }
    if include_customer_details and customer is not None:
        local, _, dom = customer.email.partition("@")
        masked = f"{local[:2]}***@{dom}" if local and dom else customer.email
        payload["customer_name"] = customer.full_name
        payload["customer_masked_email"] = masked
    return payload


@support_router.get("/cases")
async def list_my_support_cases(
    status: SupportCaseStatus | None = Query(default=None),
    cursor: str | None = Query(default=None),
    limit: int = Query(default=25, ge=1, le=100),
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    stmt = select(SupportCase).where(SupportCase.user_id == auth.user.id)
    if status is not None:
        stmt = stmt.where(SupportCase.status == status.value)
    if cursor:
        cur_dt, cur_id = decode_cursor(cursor)
        stmt = stmt.where(
            or_(
                SupportCase.created_at < cur_dt,
                and_(SupportCase.created_at == cur_dt, SupportCase.id < cur_id),
            )
        )
    rows = list(
        (
            await db.execute(
                stmt.order_by(SupportCase.created_at.desc(), SupportCase.id.desc()).limit(limit + 1)
            )
        )
        .scalars()
        .all()
    )
    has_more = len(rows) > limit
    page = rows[:limit]
    next_cursor = encode_cursor(page[-1].created_at, page[-1].id) if has_more and page else None
    return {
        "items": [_serialize_case(c) for c in page],
        "next_cursor": next_cursor,
        "has_more": has_more,
    }


@support_router.post("/cases", status_code=201)
async def create_support_case(
    body: CreateSupportCaseBody,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    if body.transaction_id is not None:
        tx = await db.get(LedgerTransaction, body.transaction_id)
        if tx is None:
            raise NotFoundError("TRANSACTION_NOT_FOUND", "Referenced transaction not found.")

    now = datetime.now(UTC)
    case = SupportCase(
        reference=generate_reference("CAS"),
        user_id=auth.user.id,
        transaction_id=body.transaction_id,
        subject=body.subject.strip(),
        category=body.category.strip().upper(),
        priority=body.priority.value,
        status=SupportCaseStatus.OPEN.value,
        created_at=now,
        updated_at=now,
    )
    db.add(case)
    await db.flush()

    note = SupportCaseNote(
        case_id=case.id,
        author_user_id=auth.user.id,
        author_role=auth.role.value,
        body=body.description.strip(),
        is_internal=False,
        created_at=now,
    )
    db.add(note)
    await db.flush()

    await record_audit_log(
        db,
        actor_user_id=auth.user.id,
        actor_role=auth.role.value,
        action="SUPPORT_CASE_CREATED",
        target_type="SUPPORT_CASE",
        target_id=str(case.id),
        new_state={"reference": case.reference, "category": case.category, "priority": case.priority},
    )
    await db.commit()
    return {
        **_serialize_case(case),
        "notes": [_serialize_note(note, {auth.user.id: auth.user})],
    }


@support_router.get("/cases/{case_id}")
async def get_my_support_case(
    case_id: uuid.UUID,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    case = await db.get(SupportCase, case_id)
    if case is None:
        raise NotFoundError("SUPPORT_CASE_NOT_FOUND", "Support case not found.")
    if case.user_id != auth.user.id and auth.role not in ADMIN_ROLES:
        raise AuthorizationError("FORBIDDEN", "Not authorized to access this support case.")

    # Customer endpoint strictly excludes internal staff notes regardless of role
    notes = list(
        (
            await db.execute(
                select(SupportCaseNote)
                .where(SupportCaseNote.case_id == case.id, SupportCaseNote.is_internal.is_(False))
                .order_by(SupportCaseNote.created_at.asc())
            )
        )
        .scalars()
        .all()
    )
    author_ids = {n.author_user_id for n in notes} | {case.user_id}
    if case.assigned_to_user_id:
        author_ids.add(case.assigned_to_user_id)
    users_map = {
        u.id: u
        for u in (await db.execute(select(User).where(User.id.in_(author_ids)))).scalars().all()
    }
    return {
        **_serialize_case(case, users_map=users_map),
        "notes": [_serialize_note(n, users_map) for n in notes],
    }


@support_router.post("/cases/{case_id}/notes", status_code=201)
async def add_customer_support_note(
    case_id: uuid.UUID,
    body: AddSupportNoteBody,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    case = await db.get(SupportCase, case_id)
    if case is None:
        raise NotFoundError("SUPPORT_CASE_NOT_FOUND", "Support case not found.")
    if case.user_id != auth.user.id:
        raise AuthorizationError("FORBIDDEN", "Only the case owner can post customer replies here.")
    if case.status == SupportCaseStatus.CLOSED.value:
        raise ValidationError("SUPPORT_CASE_CLOSED", "Closed support cases cannot accept new notes.")

    now = datetime.now(UTC)
    note = SupportCaseNote(
        case_id=case.id,
        author_user_id=auth.user.id,
        author_role=auth.role.value,
        body=body.body.strip(),
        is_internal=False,
        created_at=now,
    )
    db.add(note)
    if case.status == SupportCaseStatus.WAITING_CUSTOMER.value:
        case.status = SupportCaseStatus.IN_PROGRESS.value
    case.updated_at = now
    await db.commit()
    return _serialize_note(note, {auth.user.id: auth.user})


@admin_support_router.get("/cases")
async def admin_list_support_cases(
    status: SupportCaseStatus | None = Query(default=None),
    priority: SupportCasePriority | None = Query(default=None),
    cursor: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    auth: AuthContext = Depends(require_roles(*ADMIN_ROLES)),
    db: AsyncSession = Depends(get_db),
):
    stmt = select(SupportCase)
    if status is not None:
        stmt = stmt.where(SupportCase.status == status.value)
    if priority is not None:
        stmt = stmt.where(SupportCase.priority == priority.value)
    if cursor:
        cur_dt, cur_id = decode_cursor(cursor)
        stmt = stmt.where(
            or_(
                SupportCase.created_at < cur_dt,
                and_(SupportCase.created_at == cur_dt, SupportCase.id < cur_id),
            )
        )
    rows = list(
        (
            await db.execute(
                stmt.order_by(SupportCase.created_at.desc(), SupportCase.id.desc()).limit(limit + 1)
            )
        )
        .scalars()
        .all()
    )
    has_more = len(rows) > limit
    page = rows[:limit]
    user_ids = {c.user_id for c in page} | {c.assigned_to_user_id for c in page if c.assigned_to_user_id}
    users_map = (
        {u.id: u for u in (await db.execute(select(User).where(User.id.in_(user_ids)))).scalars().all()}
        if user_ids
        else {}
    )
    next_cursor = encode_cursor(page[-1].created_at, page[-1].id) if has_more and page else None
    open_count = int(
        (
            await db.execute(
                select(func.count(SupportCase.id)).where(
                    SupportCase.status.in_(
                        [
                            SupportCaseStatus.OPEN.value,
                            SupportCaseStatus.IN_PROGRESS.value,
                            SupportCaseStatus.WAITING_CUSTOMER.value,
                        ]
                    )
                )
            )
        ).scalar_one()
    )
    return {
        "open_count": open_count,
        "items": [_serialize_case(c, users_map=users_map, include_customer_details=True) for c in page],
        "next_cursor": next_cursor,
        "has_more": has_more,
    }


@admin_support_router.get("/cases/{case_id}")
async def admin_get_support_case(
    case_id: uuid.UUID,
    auth: AuthContext = Depends(require_roles(*ADMIN_ROLES)),
    db: AsyncSession = Depends(get_db),
):
    case = await db.get(SupportCase, case_id)
    if case is None:
        raise NotFoundError("SUPPORT_CASE_NOT_FOUND", "Support case not found.")
    notes = list(
        (
            await db.execute(
                select(SupportCaseNote)
                .where(SupportCaseNote.case_id == case.id)
                .order_by(SupportCaseNote.created_at.asc())
            )
        )
        .scalars()
        .all()
    )
    author_ids = {n.author_user_id for n in notes} | {case.user_id}
    if case.assigned_to_user_id:
        author_ids.add(case.assigned_to_user_id)
    users_map = {
        u.id: u
        for u in (await db.execute(select(User).where(User.id.in_(author_ids)))).scalars().all()
    }
    return {
        **_serialize_case(case, users_map=users_map, include_customer_details=True),
        "notes": [_serialize_note(n, users_map) for n in notes],
    }


@admin_support_router.post("/cases/{case_id}/notes", status_code=201)
async def admin_add_support_note(
    case_id: uuid.UUID,
    body: AdminAddSupportNoteBody,
    auth: AuthContext = Depends(require_roles(*ADMIN_ROLES)),
    db: AsyncSession = Depends(get_db),
):
    case = await db.get(SupportCase, case_id)
    if case is None:
        raise NotFoundError("SUPPORT_CASE_NOT_FOUND", "Support case not found.")
    now = datetime.now(UTC)
    note = SupportCaseNote(
        case_id=case.id,
        author_user_id=auth.user.id,
        author_role=auth.role.value,
        body=body.body.strip(),
        is_internal=body.is_internal,
        created_at=now,
    )
    db.add(note)
    if case.status == SupportCaseStatus.OPEN.value and not body.is_internal:
        case.status = SupportCaseStatus.IN_PROGRESS.value
    case.updated_at = now
    await db.flush()
    await record_audit_log(
        db,
        actor_user_id=auth.user.id,
        actor_role=auth.role.value,
        action="SUPPORT_CASE_NOTE_ADDED",
        target_type="SUPPORT_CASE",
        target_id=str(case.id),
        new_state={"is_internal": body.is_internal},
    )
    await db.commit()
    return _serialize_note(note, {auth.user.id: auth.user})


@admin_support_router.patch("/cases/{case_id}")
async def admin_update_support_case(
    case_id: uuid.UUID,
    body: UpdateSupportCaseBody,
    auth: AuthContext = Depends(require_roles(*ADMIN_ROLES)),
    db: AsyncSession = Depends(get_db),
):
    case = await db.get(SupportCase, case_id)
    if case is None:
        raise NotFoundError("SUPPORT_CASE_NOT_FOUND", "Support case not found.")
    prev = {"status": case.status, "priority": case.priority, "assigned_to_user_id": str(case.assigned_to_user_id) if case.assigned_to_user_id else None}
    now = datetime.now(UTC)

    if body.unassign:
        case.assigned_to_user_id = None
    elif body.assigned_to_user_id is not None:
        staff = await db.get(User, body.assigned_to_user_id)
        if staff is None:
            raise NotFoundError("USER_NOT_FOUND", "Assignee user not found.")
        case.assigned_to_user_id = staff.id

    if body.priority is not None:
        case.priority = body.priority.value
    if body.status is not None:
        case.status = body.status.value
        if body.status in (SupportCaseStatus.RESOLVED, SupportCaseStatus.CLOSED):
            case.resolved_at = now
        else:
            case.resolved_at = None
        if body.status in (SupportCaseStatus.WAITING_CUSTOMER, SupportCaseStatus.RESOLVED):
            db.add(
                Notification(
                    user_id=case.user_id,
                    title=f"Support case {case.reference} updated",
                    message=f"Status updated to {case.status}. View your case in Help & Support.",
                    category="SUPPORT",
                    severity="INFO",
                    metadata_json={"support_case_id": str(case.id), "reference": case.reference},
                )
            )
    case.updated_at = now
    await db.flush()
    await record_audit_log(
        db,
        actor_user_id=auth.user.id,
        actor_role=auth.role.value,
        action="SUPPORT_CASE_UPDATED",
        target_type="SUPPORT_CASE",
        target_id=str(case.id),
        previous_state=prev,
        new_state={
            "status": case.status,
            "priority": case.priority,
            "assigned_to_user_id": str(case.assigned_to_user_id) if case.assigned_to_user_id else None,
        },
    )
    await db.commit()
    return _serialize_case(case)
