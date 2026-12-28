import csv
import hashlib
import io
import secrets
import uuid

from fastapi import APIRouter, Depends, Header, Query
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from nexora.core.database import get_db, get_session_factory, run_with_deadlock_retry
from nexora.core.enums import (
    ADMIN_ROLES,
    PRIVILEGED_FINANCE_ROLES,
    EntryType,
    LedgerAccountType,
    SpendingCategory,
    TransactionStatus,
    TransactionType,
    UserRole,
    WalletStatus,
)
from nexora.core.exceptions import AuthorizationError, ConflictError, NotFoundError, ValidationError
from nexora.core.money import (
    StrictMoneyMinor,
    format_minor,
    resolve_minor_from_input,
    validate_currency,
    validate_positive_minor,
)
from nexora.core.rate_limit import rate_limiter
from nexora.modules.analytics.budget_alerts import evaluate_budget_thresholds
from nexora.modules.audit.service import record_audit_log
from nexora.modules.auth.dependencies import AuthContext, get_current_auth
from nexora.modules.auth.pin_service import require_payment_pin_if_enabled
from nexora.modules.fees.service import calculate_fee_for_operation
from nexora.modules.idempotency.service import acquire_idempotency, complete_idempotency
from nexora.modules.ledger.service import (
    LedgerLeg,
    OutboxEventSpec,
    ensure_system_accounts,
    generate_reference,
    get_wallet_accounts,
    post_double_entry_transaction,
)
from nexora.modules.merchant.models import Merchant, MerchantPaymentLink, MerchantSettlement
from nexora.modules.risk.service import evaluate_outgoing_risk
from nexora.modules.user.models import User
from nexora.modules.wallet.models import Wallet
from nexora.modules.wallet.service import (
    create_wallet_for_user,
    get_default_wallet_for_user,
    serialize_wallet,
)

merchants_router = APIRouter(prefix="/merchants", tags=["Merchants"])
merchant_payments_router = APIRouter(prefix="/merchant-payments", tags=["Merchant Payments"])


class RegisterMerchantRequest(BaseModel):
    business_name: str = Field(min_length=2, max_length=150)
    category: SpendingCategory = SpendingCategory.MERCHANT_RETAIL
    currency: str = Field(default="INR", min_length=3, max_length=3)
    webhook_url: str | None = Field(default=None, max_length=300)


class CreatePaymentLinkRequest(BaseModel):
    amount_minor: StrictMoneyMinor | None = None
    amount: str | None = Field(default=None, min_length=1, max_length=32)
    currency: str = Field(default="INR", min_length=3, max_length=3)
    description: str | None = Field(default=None, max_length=255)


class PayMerchantRequest(BaseModel):
    merchant_id: uuid.UUID | None = None
    merchant_code: str | None = None
    payment_link_reference: str | None = None
    source_wallet_id: uuid.UUID | None = None
    amount_minor: StrictMoneyMinor | None = None
    amount: str | None = Field(default=None, min_length=1, max_length=32)
    currency: str = Field(default="INR", min_length=3, max_length=3)
    description: str | None = Field(default=None, max_length=255)


class SettleMerchantRequest(BaseModel):
    amount_minor: StrictMoneyMinor | None = None
    amount: str | None = Field(default=None, min_length=1, max_length=32)


@merchants_router.get("")
async def list_merchants(
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    res = await db.execute(select(Merchant).order_by(Merchant.created_at.desc()))
    items = []
    for m in res.scalars().all():
        wallet = await db.get(Wallet, m.wallet_id)
        wallet_info = (
            await serialize_wallet(db, wallet)
            if wallet and (m.owner_user_id == auth.user.id or auth.role in ADMIN_ROLES)
            else None
        )
        items.append(
            {
                "id": str(m.id),
                "merchant_code": m.merchant_code,
                "business_name": m.business_name,
                "category": m.category,
                "currency": wallet.currency if wallet else "INR",
                "static_qr_payload": f"nxpay://pay?mc={m.merchant_code}&cu={wallet.currency if wallet else 'INR'}",
                "webhook_url": m.webhook_url,
                "webhook_key_version": m.webhook_key_version,
                "has_webhook_secret": bool(m.webhook_secret_hash),
                "status": m.status,
                "wallet_id": str(m.wallet_id),
                "owner_user_id": str(m.owner_user_id),
                "is_mine": m.owner_user_id == auth.user.id,
                "wallet": wallet_info,
                "created_at": m.created_at.isoformat(),
            }
        )
    return {"items": items}


@merchants_router.post("", status_code=201)
async def register_merchant(
    body: RegisterMerchantRequest,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    spec = validate_currency(body.currency)
    code = f"MRC-{secrets.token_hex(4).upper()}"
    merchant_wallet = await create_wallet_for_user(
        db,
        user_id=auth.user.id,
        currency=spec.code,
        label=f"Merchant: {body.business_name.strip()[:40]}",
        is_default=False,
    )
    merchant = Merchant(
        owner_user_id=auth.user.id,
        wallet_id=merchant_wallet.id,
        merchant_code=code,
        business_name=body.business_name.strip(),
        category=body.category.value,
        status="ACTIVE",
        webhook_url=body.webhook_url,
    )
    db.add(merchant)
    user = await db.get(User, auth.user.id)
    if user and user.role == UserRole.CUSTOMER.value:
        user.role = UserRole.MERCHANT.value
    await db.flush()
    await record_audit_log(
        db,
        actor_user_id=auth.user.id,
        actor_role=auth.user.role,
        action="MERCHANT_REGISTERED",
        target_type="MERCHANT",
        target_id=str(merchant.id),
        new_state={"merchant_code": code, "business_name": merchant.business_name},
    )
    await db.commit()
    return {
        "id": str(merchant.id),
        "merchant_code": merchant.merchant_code,
        "business_name": merchant.business_name,
        "category": merchant.category,
        "status": merchant.status,
        "wallet_id": str(merchant.wallet_id),
        "wallet": await serialize_wallet(db, merchant_wallet),
        "created_at": merchant.created_at.isoformat(),
    }


@merchants_router.get("/payment-links/{reference}")
async def lookup_payment_link(
    reference: str,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    """Resolve a scanned QR or shared payment link reference (MPL-...) for instant checkout preview."""
    link = (
        await db.execute(
            select(MerchantPaymentLink).where(MerchantPaymentLink.reference == reference.strip().upper())
        )
    ).scalar_one_or_none()
    if link is None:
        raise NotFoundError("PAYMENT_LINK_NOT_FOUND", "Payment link reference was not found.")
    merchant = await db.get(Merchant, link.merchant_id)
    if merchant is None:
        raise NotFoundError("MERCHANT_NOT_FOUND", "Merchant store not found.")
    return {
        "id": str(link.id),
        "reference": link.reference,
        "merchant_id": str(merchant.id),
        "merchant_code": merchant.merchant_code,
        "business_name": merchant.business_name,
        "category": merchant.category,
        "merchant_status": merchant.status,
        "amount_minor": link.amount_minor,
        "amount_formatted": format_minor(link.amount_minor, link.currency) if link.amount_minor else None,
        "currency": link.currency,
        "description": link.description,
        "qr_payload": link.qr_payload,
        "status": link.status,
        "created_at": link.created_at.isoformat(),
    }


@merchants_router.get("/{merchant_id}/payment-links")
async def list_payment_links(
    merchant_id: uuid.UUID,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    merchant = await db.get(Merchant, merchant_id)
    if merchant is None:
        raise NotFoundError("MERCHANT_NOT_FOUND", "Merchant not found.")
    res = await db.execute(
        select(MerchantPaymentLink)
        .where(MerchantPaymentLink.merchant_id == merchant.id)
        .order_by(MerchantPaymentLink.created_at.desc())
    )
    return {
        "items": [
            {
                "id": str(pl.id),
                "reference": pl.reference,
                "amount_minor": pl.amount_minor,
                "amount_formatted": format_minor(pl.amount_minor, pl.currency) if pl.amount_minor else None,
                "currency": pl.currency,
                "description": pl.description,
                "qr_payload": pl.qr_payload,
                "status": pl.status,
                "created_at": pl.created_at.isoformat(),
            }
            for pl in res.scalars().all()
        ]
    }


@merchants_router.post("/{merchant_id}/payment-links", status_code=201)
async def create_payment_link(
    merchant_id: uuid.UUID,
    body: CreatePaymentLinkRequest,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    merchant = await db.get(Merchant, merchant_id)
    if merchant is None:
        raise NotFoundError("MERCHANT_NOT_FOUND", "Merchant not found.")
    if merchant.owner_user_id != auth.user.id and auth.role not in ADMIN_ROLES:
        raise AuthorizationError("FORBIDDEN", "Only the merchant owner can create payment links.")
    spec = validate_currency(body.currency)
    resolved_link_minor = (
        resolve_minor_from_input(body.amount_minor, body.amount, spec.code)
        if (body.amount_minor is not None or body.amount is not None)
        else None
    )
    ref = generate_reference("MPL")
    amt_part = f"&am={resolved_link_minor}" if resolved_link_minor else ""
    qr_payload = f"nxpay://pay?mc={merchant.merchant_code}&ref={ref}&cu={spec.code}{amt_part}"
    link = MerchantPaymentLink(
        merchant_id=merchant.id,
        reference=ref,
        amount_minor=resolved_link_minor,
        currency=spec.code,
        description=body.description or f"Pay {merchant.business_name}",
        qr_payload=qr_payload,
        status="ACTIVE",
    )
    db.add(link)
    await db.commit()
    return {
        "id": str(link.id),
        "merchant_id": str(merchant.id),
        "merchant_code": merchant.merchant_code,
        "reference": link.reference,
        "amount_minor": link.amount_minor,
        "currency": link.currency,
        "description": link.description,
        "qr_payload": link.qr_payload,
        "status": link.status,
        "created_at": link.created_at.isoformat(),
    }


@merchants_router.post("/{merchant_id}/settlements", status_code=201)
async def settle_merchant_wallet(
    merchant_id: uuid.UUID,
    body: SettleMerchantRequest,
    idempotency_key: str = Header(..., alias="Idempotency-Key"),
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    await rate_limiter.check_and_increment(f"merchant:settle:{auth.user.id}", limit=30, window_seconds=60)
    merchant = await db.get(Merchant, merchant_id)
    if merchant is None:
        raise NotFoundError("MERCHANT_NOT_FOUND", "Merchant not found.")
    if merchant.owner_user_id != auth.user.id and auth.role not in ADMIN_ROLES:
        raise AuthorizationError("FORBIDDEN", "Not authorized to settle this merchant.")

    wallet = await db.get(Wallet, merchant.wallet_id)
    if wallet is None:
        raise NotFoundError("WALLET_NOT_FOUND", "Merchant wallet not found.")
    resolved_settle_minor = resolve_minor_from_input(body.amount_minor, body.amount, wallet.currency)

    idem = await acquire_idempotency(
        db,
        user_id=auth.user.id,
        operation="MERCHANT_SETTLEMENT",
        idempotency_key=idempotency_key,
        payload={"merchant_id": str(merchant_id), "amount_minor": resolved_settle_minor},
    )
    if not idem.is_new and idem.replay_body is not None:
        return JSONResponse(
            status_code=idem.replay_status_code or 200,
            content={**idem.replay_body, "idempotent_replay": True},
        )

    await evaluate_outgoing_risk(
        db,
        user_id=auth.user.id,
        wallet=wallet,
        operation="MERCHANT_SETTLEMENT",
        amount_minor=resolved_settle_minor,
        currency=wallet.currency,
        step_up_verified=auth.step_up_verified,
        enforce=True,
    )

    sys_accounts = await ensure_system_accounts(db, wallet.currency, shard_key=wallet.id)
    clearing = sys_accounts[LedgerAccountType.SYSTEM_SETTLEMENT_CLEARING]
    m_avail, _ = await get_wallet_accounts(db, wallet.id)
    bank_ref = generate_reference("STL")

    tx = await post_double_entry_transaction(
        db,
        tx_type=TransactionType.MERCHANT_SETTLEMENT,
        status=TransactionStatus.SUCCEEDED,
        currency=wallet.currency,
        amount_minor=resolved_settle_minor,
        legs=[
            LedgerLeg(
                account_id=m_avail.id,
                entry_type=EntryType.DEBIT,
                amount_minor=resolved_settle_minor,
                description=f"Merchant settlement payout {bank_ref}",
            ),
            LedgerLeg(
                account_id=clearing.id,
                entry_type=EntryType.CREDIT,
                amount_minor=resolved_settle_minor,
                description=f"Simulated external bank settlement {bank_ref}",
            ),
        ],
        initiator_user_id=auth.user.id,
        source_wallet_id=wallet.id,
        external_reference=bank_ref,
        category=SpendingCategory.WITHDRAWAL.value,
        description=f"Merchant payout settlement for {merchant.business_name}",
        metadata={"merchant_id": str(merchant.id), "bank_reference": bank_ref},
        actor_id=auth.user.id,
        transition_reason="Merchant settlement posted to clearing account",
    )
    settlement = MerchantSettlement(
        merchant_id=merchant.id,
        transaction_id=tx.id,
        amount_minor=resolved_settle_minor,
        currency=wallet.currency,
        bank_reference=bank_ref,
        status="SUCCEEDED",
    )
    db.add(settlement)
    resp = {
        "settlement_id": str(settlement.id),
        "transaction_id": str(tx.id),
        "reference": tx.reference,
        "bank_reference": bank_ref,
        "amount_minor": resolved_settle_minor,
        "amount_formatted": format_minor(resolved_settle_minor, wallet.currency),
        "currency": wallet.currency,
        "status": "SUCCEEDED",
        "idempotent_replay": False,
    }
    await complete_idempotency(
        db,
        record_id=idem.record.id,
        resource_id=tx.id,
        status_code=201,
        response_body=resp,
    )
    await db.commit()
    return JSONResponse(status_code=201, content=resp)


@merchants_router.get("/{merchant_id}/settlements")
async def list_merchant_settlements(
    merchant_id: uuid.UUID,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    merchant = await db.get(Merchant, merchant_id)
    if merchant is None:
        raise NotFoundError("MERCHANT_NOT_FOUND", "Merchant not found.")
    if merchant.owner_user_id != auth.user.id and auth.role not in ADMIN_ROLES:
        raise AuthorizationError("FORBIDDEN", "Not authorized to inspect settlements for this merchant.")
    res = await db.execute(
        select(MerchantSettlement)
        .where(MerchantSettlement.merchant_id == merchant.id)
        .order_by(MerchantSettlement.created_at.desc())
        .limit(50)
    )
    return {
        "items": [
            {
                "id": str(s.id),
                "transaction_id": str(s.transaction_id),
                "bank_reference": s.bank_reference,
                "amount_minor": s.amount_minor,
                "amount_formatted": format_minor(s.amount_minor, s.currency),
                "currency": s.currency,
                "status": s.status,
                "created_at": s.created_at.isoformat(),
            }
            for s in res.scalars().all()
        ]
    }


@merchants_router.post("/{merchant_id}/webhook-secret/rotate")
async def rotate_merchant_webhook_secret(
    merchant_id: uuid.UUID,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    """Rotate merchant HMAC webhook signing key and reveal the raw secret once."""
    merchant = await db.get(Merchant, merchant_id)
    if merchant is None:
        raise NotFoundError("MERCHANT_NOT_FOUND", "Merchant not found.")
    if merchant.owner_user_id != auth.user.id and auth.role not in PRIVILEGED_FINANCE_ROLES:
        raise AuthorizationError("FORBIDDEN", "Not authorized to rotate webhook secret for this merchant.")

    raw_secret = f"whsec_{secrets.token_hex(24)}"
    secret_hash = hashlib.sha256(raw_secret.encode("utf-8")).hexdigest()
    next_version = 1 if merchant.webhook_secret_hash is None else (merchant.webhook_key_version + 1)
    merchant.webhook_secret_hash = secret_hash
    merchant.webhook_key_version = next_version

    await record_audit_log(
        db,
        actor_user_id=auth.user.id,
        actor_role=auth.role.value,
        action="MERCHANT_WEBHOOK_SECRET_ROTATED",
        target_type="MERCHANT",
        target_id=str(merchant.id),
        new_state={"webhook_key_version": next_version, "secret_prefix": raw_secret[:12]},
    )
    await db.commit()
    return {
        "merchant_id": str(merchant.id),
        "webhook_key_version": next_version,
        "webhook_secret": raw_secret,
        "secret_prefix": raw_secret[:12],
        "notice": "Store this webhook secret securely; it will not be displayed again.",
    }


@merchants_router.get("/{merchant_id}/reports/settlements")
async def export_merchant_settlements_report(
    merchant_id: uuid.UUID,
    format: str = Query(default="csv", pattern="^(csv|json)$"),
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    """Export merchant settlements report in CSV or JSON format."""
    merchant = await db.get(Merchant, merchant_id)
    if merchant is None:
        raise NotFoundError("MERCHANT_NOT_FOUND", "Merchant not found.")
    if merchant.owner_user_id != auth.user.id and auth.role not in ADMIN_ROLES:
        raise AuthorizationError("FORBIDDEN", "Not authorized to export reports for this merchant.")

    res = await db.execute(
        select(MerchantSettlement)
        .where(MerchantSettlement.merchant_id == merchant.id)
        .order_by(MerchantSettlement.created_at.desc())
        .limit(500)
    )
    rows = list(res.scalars().all())
    if format == "json":
        return {
            "merchant_id": str(merchant.id),
            "merchant_code": merchant.merchant_code,
            "count": len(rows),
            "items": [
                {
                    "id": str(s.id),
                    "transaction_id": str(s.transaction_id),
                    "bank_reference": s.bank_reference,
                    "currency": s.currency,
                    "amount_minor": s.amount_minor,
                    "amount_formatted": format_minor(s.amount_minor, s.currency),
                    "status": s.status,
                    "created_at": s.created_at.isoformat(),
                }
                for s in rows
            ],
        }

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["settlement_id", "transaction_id", "bank_reference", "currency", "amount_minor", "status", "created_at"])
    for s in rows:
        writer.writerow([str(s.id), str(s.transaction_id), s.bank_reference, s.currency, s.amount_minor, s.status, s.created_at.isoformat()])
    return Response(
        content=buf.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="merchant_{merchant.merchant_code}_settlements.csv"'},
    )


@merchant_payments_router.post("", status_code=201)
async def pay_merchant(
    body: PayMerchantRequest,
    idempotency_key: str = Header(..., alias="Idempotency-Key"),
    auth: AuthContext = Depends(require_payment_pin_if_enabled),
):
    factory = get_session_factory()

    async def _run() -> tuple[int, dict]:
        async with factory() as session:
            try:
                idem = await acquire_idempotency(
                    session,
                    user_id=auth.user.id,
                    operation="MERCHANT_PAYMENT",
                    idempotency_key=idempotency_key,
                    payload=body.model_dump(mode="json"),
                )
                if not idem.is_new and idem.replay_body is not None:
                    await session.commit()
                    return idem.replay_status_code or 200, {**idem.replay_body, "idempotent_replay": True}

                link = None
                merchant = None
                if body.payment_link_reference:
                    link_res = await session.execute(
                        select(MerchantPaymentLink)
                        .where(MerchantPaymentLink.reference == body.payment_link_reference.strip())
                        .with_for_update()
                    )
                    link = link_res.scalar_one_or_none()
                    if link is None:
                        raise NotFoundError("PAYMENT_LINK_NOT_FOUND", "Merchant payment link not found.")
                    if link.status != "ACTIVE":
                        raise ConflictError("PAYMENT_LINK_INACTIVE", f"Payment link is '{link.status}'.")
                    merchant = await session.get(Merchant, link.merchant_id)
                elif body.merchant_id:
                    merchant = await session.get(Merchant, body.merchant_id)
                elif body.merchant_code:
                    m_res = await session.execute(
                        select(Merchant).where(Merchant.merchant_code == body.merchant_code.strip().upper())
                    )
                    merchant = m_res.scalar_one_or_none()
                else:
                    raise ValidationError(
                        "MERCHANT_REQUIRED",
                        "Provide merchant_id, merchant_code, or payment_link_reference.",
                    )

                if merchant is None:
                    raise NotFoundError("MERCHANT_NOT_FOUND", "Merchant not found.")
                if merchant.status != "ACTIVE":
                    raise ConflictError("MERCHANT_SUSPENDED", "Merchant is currently suspended.")
                if merchant.owner_user_id == auth.user.id:
                    raise ValidationError("SELF_MERCHANT_PAYMENT", "Cannot pay your own merchant wallet.")

                merchant_wallet = await session.get(Wallet, merchant.wallet_id)
                if merchant_wallet is None:
                    raise NotFoundError("WALLET_NOT_FOUND", "Merchant wallet not found.")
                if merchant_wallet.status != WalletStatus.ACTIVE.value:
                    raise ConflictError(
                        "MERCHANT_WALLET_UNAVAILABLE",
                        f"Merchant wallet in status '{merchant_wallet.status}' cannot accept payments.",
                    )

                spec = validate_currency(link.currency if link else body.currency)
                if merchant_wallet.currency != spec.code:
                    raise ValidationError(
                        "CURRENCY_MISMATCH",
                        f"Merchant accepts {merchant_wallet.currency}, not {spec.code}.",
                    )

                if link and link.amount_minor:
                    amount_minor = link.amount_minor
                else:
                    amount_minor = resolve_minor_from_input(body.amount_minor, body.amount, spec.code)
                validate_positive_minor(amount_minor)

                payer_wallet = (
                    await session.get(Wallet, body.source_wallet_id)
                    if body.source_wallet_id
                    else await get_default_wallet_for_user(session, user_id=auth.user.id, currency=spec.code)
                )
                if payer_wallet is None or payer_wallet.user_id != auth.user.id:
                    raise AuthorizationError("WALLET_ACCESS_DENIED", "Invalid source wallet.")

                risk_res = await evaluate_outgoing_risk(
                    session,
                    user_id=auth.user.id,
                    wallet=payer_wallet,
                    operation="MERCHANT_PAYMENT",
                    amount_minor=amount_minor,
                    currency=spec.code,
                    destination_wallet_id=merchant_wallet.id,
                    step_up_verified=auth.step_up_verified,
                    enforce=True,
                )

                fee_minor, fee_policy_version = await calculate_fee_for_operation(
                    session,
                    operation_type="MERCHANT_PAYMENT",
                    currency=spec.code,
                    amount_minor=amount_minor,
                )
                net_merchant_minor = amount_minor - fee_minor

                payer_avail, _ = await get_wallet_accounts(session, payer_wallet.id)
                merch_avail, _ = await get_wallet_accounts(session, merchant_wallet.id)
                payment_legs: list[LedgerLeg] = [
                    LedgerLeg(
                        account_id=payer_avail.id,
                        entry_type=EntryType.DEBIT,
                        amount_minor=amount_minor,
                        description=f"Merchant payment to {merchant.business_name}",
                    ),
                    LedgerLeg(
                        account_id=merch_avail.id,
                        entry_type=EntryType.CREDIT,
                        amount_minor=net_merchant_minor,
                        description=f"Merchant receipt from {auth.user.full_name}",
                    ),
                ]
                if fee_minor > 0:
                    sys_accts = await ensure_system_accounts(session, spec.code, shard_key=merchant_wallet.id)
                    payment_legs.append(
                        LedgerLeg(
                            account_id=sys_accts[LedgerAccountType.SYSTEM_FEE_REVENUE].id,
                            entry_type=EntryType.CREDIT,
                            amount_minor=fee_minor,
                            description=f"Merchant fee revenue (v{fee_policy_version})",
                        )
                    )

                desc = body.description or (link.description if link else f"Payment to {merchant.business_name}")
                tx = await post_double_entry_transaction(
                    session,
                    tx_type=TransactionType.MERCHANT_PAYMENT,
                    status=TransactionStatus.SUCCEEDED,
                    currency=spec.code,
                    amount_minor=net_merchant_minor,
                    fee_minor=fee_minor,
                    legs=payment_legs,
                    initiator_user_id=auth.user.id,
                    source_wallet_id=payer_wallet.id,
                    destination_wallet_id=merchant_wallet.id,
                    category=merchant.category,
                    description=desc,
                    metadata={
                        "merchant_id": str(merchant.id),
                        "merchant_code": merchant.merchant_code,
                        "merchant_name": merchant.business_name,
                        "payment_link_reference": link.reference if link else None,
                        "risk_assessment_id": str(risk_res.assessment.id),
                        "gross_amount_minor": amount_minor,
                        "fee_policy_version": fee_policy_version,
                    },
                    actor_id=auth.user.id,
                    transition_reason="Merchant payment committed",
                    outbox_spec=OutboxEventSpec(
                        aggregate_type="MERCHANT_PAYMENT",
                        event_type="MERCHANT_PAYMENT_COMPLETED",
                        topic="nexora.events.merchants",
                        partition_key=str(merchant.id),
                        payload={
                            "payer_user_id": str(auth.user.id),
                            "merchant_owner_user_id": str(merchant.owner_user_id),
                            "merchant_id": str(merchant.id),
                            "merchant_name": merchant.business_name,
                            "amount_formatted": format_minor(amount_minor, spec.code),
                        },
                    ),
                )
                risk_res.assessment.transaction_id = tx.id
                if link is not None:
                    link.status = "PAID"
                await evaluate_budget_thresholds(
                    session,
                    user_id=auth.user.id,
                    currency=spec.code,
                    category=merchant.category,
                )

                resp = {
                    "transaction_id": str(tx.id),
                    "reference": tx.reference,
                    "merchant_id": str(merchant.id),
                    "merchant_code": merchant.merchant_code,
                    "business_name": merchant.business_name,
                    "currency": tx.currency,
                    "amount_minor": tx.amount_minor,
                    "gross_amount_minor": amount_minor,
                    "fee_minor": fee_minor,
                    "fee_policy_version": fee_policy_version or None,
                    "amount_formatted": format_minor(tx.amount_minor, tx.currency),
                    "status": tx.status,
                    "created_at": tx.created_at.isoformat(),
                    "idempotent_replay": False,
                }
                await complete_idempotency(
                    session,
                    record_id=idem.record.id,
                    resource_id=tx.id,
                    status_code=201,
                    response_body=resp,
                )
                await session.commit()
                return 201, resp
            except Exception:
                await session.rollback()
                raise

    status_code, payload = await run_with_deadlock_retry(_run)
    return JSONResponse(status_code=status_code, content=payload)
