import uuid

from fastapi import APIRouter, Depends
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from nexora.core.database import get_db
from nexora.core.exceptions import ConflictError, NotFoundError, ValidationError
from nexora.modules.auth.dependencies import AuthContext, get_current_auth
from nexora.modules.contacts.models import Beneficiary
from nexora.modules.user.models import User
from nexora.modules.user.resolver import mask_email, mask_phone, resolve_user_by_identifier

router = APIRouter(prefix="/contacts", tags=["Saved Beneficiaries"])


class SaveBeneficiaryRequest(BaseModel):
    beneficiary_user_id: uuid.UUID | None = None
    email: EmailStr | None = None
    identifier: str | None = Field(default=None, min_length=2, max_length=255)
    nickname: str | None = Field(default=None, max_length=80)
    is_favorite: bool = False


class UpdateBeneficiaryRequest(BaseModel):
    nickname: str | None = Field(default=None, max_length=80)
    is_favorite: bool | None = None


@router.get("")
async def list_beneficiaries(
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    res = await db.execute(
        select(Beneficiary, User)
        .join(User, User.id == Beneficiary.beneficiary_user_id)
        .where(Beneficiary.user_id == auth.user.id, User.status == "ACTIVE")
        .order_by(Beneficiary.is_favorite.desc(), Beneficiary.last_paid_at.desc().nullslast(), Beneficiary.created_at.desc())
    )
    return {
        "items": [
            {
                "id": str(b.id),
                "beneficiary_user_id": str(u.id),
                "full_name": u.full_name,
                "pay_handle": u.pay_handle,
                "email": u.email,
                "masked_email": mask_email(u.email),
                "masked_phone": mask_phone(u.phone),
                "nickname": b.nickname,
                "is_favorite": b.is_favorite,
                "is_verified": bool(u.email_verified or u.phone_verified),
                "last_paid_at": b.last_paid_at.isoformat() if b.last_paid_at else None,
                "created_at": b.created_at.isoformat(),
            }
            for b, u in res.all()
        ]
    }


@router.post("", status_code=201)
async def add_beneficiary(
    body: SaveBeneficiaryRequest,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    if body.beneficiary_user_id is None and body.email is None and not body.identifier:
        raise ValidationError("BENEFICIARY_REQUIRED", "Provide beneficiary_user_id, email, or identifier.")

    target = await resolve_user_by_identifier(
        db,
        user_id=body.beneficiary_user_id,
        email=body.email,
        identifier=body.identifier,
    )

    if target is None or target.status != "ACTIVE":
        raise NotFoundError("BENEFICIARY_NOT_FOUND", "Active recipient account was not found.")
    if target.id == auth.user.id:
        raise ValidationError("SELF_BENEFICIARY", "You cannot add yourself as a beneficiary.")

    existing = (
        await db.execute(
            select(Beneficiary).where(
                Beneficiary.user_id == auth.user.id,
                Beneficiary.beneficiary_user_id == target.id,
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        raise ConflictError("BENEFICIARY_EXISTS", "Recipient is already in your saved beneficiaries.")

    b = Beneficiary(
        user_id=auth.user.id,
        beneficiary_user_id=target.id,
        nickname=body.nickname.strip() if body.nickname else None,
        is_favorite=body.is_favorite,
    )
    db.add(b)
    await db.commit()
    return {
        "id": str(b.id),
        "beneficiary_user_id": str(target.id),
        "full_name": target.full_name,
        "pay_handle": target.pay_handle,
        "email": target.email,
        "masked_email": mask_email(target.email),
        "masked_phone": mask_phone(target.phone),
        "nickname": b.nickname,
        "is_favorite": b.is_favorite,
        "is_verified": bool(target.email_verified or target.phone_verified),
        "last_paid_at": None,
        "created_at": b.created_at.isoformat(),
    }


@router.patch("/{beneficiary_id}")
async def update_beneficiary(
    beneficiary_id: uuid.UUID,
    body: UpdateBeneficiaryRequest,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    b = await db.get(Beneficiary, beneficiary_id)
    if b is None or b.user_id != auth.user.id:
        raise NotFoundError("BENEFICIARY_NOT_FOUND", "Beneficiary not found.")
    if body.nickname is not None:
        b.nickname = body.nickname.strip() or None
    if body.is_favorite is not None:
        b.is_favorite = body.is_favorite
    await db.commit()
    return {
        "id": str(b.id),
        "nickname": b.nickname,
        "is_favorite": b.is_favorite,
    }


@router.delete("/{beneficiary_id}")
async def delete_beneficiary(
    beneficiary_id: uuid.UUID,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    b = await db.get(Beneficiary, beneficiary_id)
    if b is None or b.user_id != auth.user.id:
        raise NotFoundError("BENEFICIARY_NOT_FOUND", "Beneficiary not found.")
    await db.delete(b)
    await db.commit()
    return {"status": "deleted", "id": str(beneficiary_id)}
