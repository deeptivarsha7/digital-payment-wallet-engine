"""Idempotent demo data seeder for Nexora Wallet."""
import asyncio
import secrets

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from nexora.core.config import get_settings
from nexora.core.database import dispose_database, get_session_factory
from nexora.core.enums import (
    EntryType,
    LedgerAccountType,
    PaymentMethodType,
    TransactionStatus,
    TransactionType,
    UserRole,
)
from nexora.core.security import hash_password
from nexora.modules.auth.models import UserCredential
from nexora.modules.contacts.models import Beneficiary
from nexora.modules.funding.models import PaymentMethod
from nexora.modules.ledger.service import (
    LedgerLeg,
    ensure_system_accounts,
    get_wallet_accounts,
    post_double_entry_transaction,
)
from nexora.modules.merchant.models import Merchant, MerchantPaymentLink
from nexora.modules.notification.models import Notification
from nexora.modules.user.models import User
from nexora.modules.wallet.models import Wallet
from nexora.modules.wallet.service import create_wallet_for_user, get_default_wallet_for_user


async def _ensure_flagship_demo_extensions(db: AsyncSession) -> None:
    """Idempotently add multi-currency USD vault, beneficiary favorite, handles, default bank, and sample QR link."""
    for mail, default_handle in (
        ("admin@nexora.dev", "admin"),
        ("aarav@nexora.dev", "aarav"),
        ("diya@nexora.dev", "diya"),
        ("merchant@nexora.dev", "merchant"),
    ):
        u_row = (await db.execute(select(User).where(User.email == mail))).scalar_one_or_none()
        if u_row is not None and not u_row.pay_handle:
            u_row.pay_handle = default_handle

    aarav = (await db.execute(select(User).where(User.email == "aarav@nexora.dev"))).scalar_one_or_none()
    diya = (await db.execute(select(User).where(User.email == "diya@nexora.dev"))).scalar_one_or_none()
    if aarav is not None:
        pm_res = await db.execute(select(PaymentMethod).where(PaymentMethod.user_id == aarav.id))
        pms = pm_res.scalars().all()
        if pms and not any(p.is_default for p in pms):
            pms[0].is_default = True
    merchant_x = (
        await db.execute(select(Merchant).where(Merchant.merchant_code == "MRC-NEXORA01"))
    ).scalar_one_or_none()

    if merchant_x is not None:
        mpl = (
            await db.execute(select(MerchantPaymentLink).where(MerchantPaymentLink.reference == "MPL-NEXORACAFE"))
        ).scalar_one_or_none()
        if mpl is None:
            db.add(
                MerchantPaymentLink(
                    merchant_id=merchant_x.id,
                    reference="MPL-NEXORACAFE",
                    amount_minor=45_000,
                    currency="INR",
                    description="Smart Desk Lamp & USB-C Hub",
                    qr_payload="nxpay://pay?mc=MRC-NEXORA01&ref=MPL-NEXORACAFE&cu=INR&am=45000",
                    status="ACTIVE",
                )
            )

    if aarav is not None:
        usd_existing = (
            await db.execute(select(Wallet).where(Wallet.user_id == aarav.id, Wallet.currency == "USD"))
        ).scalar_one_or_none()
        if usd_existing is None:
            usd_a = await create_wallet_for_user(
                db, user_id=aarav.id, currency="USD", label="Global USD Vault", is_default=False
            )
            usd_a_avail, _ = await get_wallet_accounts(db, usd_a.id)
            sys_usd_a = await ensure_system_accounts(db, "USD", shard_key=usd_a.id)
            await post_double_entry_transaction(
                db,
                tx_type=TransactionType.FUNDING,
                status=TransactionStatus.SUCCEEDED,
                currency="USD",
                amount_minor=25_000,
                legs=[
                    LedgerLeg(
                        account_id=sys_usd_a[LedgerAccountType.SYSTEM_EXTERNAL_FUNDING].id,
                        entry_type=EntryType.DEBIT,
                        amount_minor=25_000,
                        description="Demo seed USD funding",
                    ),
                    LedgerLeg(
                        account_id=usd_a_avail.id,
                        entry_type=EntryType.CREDIT,
                        amount_minor=25_000,
                        description="Initial USD vault balance $250.00",
                    ),
                ],
                initiator_user_id=aarav.id,
                destination_wallet_id=usd_a.id,
                category="FUNDING",
                description="Initial USD multi-currency vault opening balance",
            )
            db.add(
                Notification(
                    user_id=aarav.id,
                    title="Multi-Currency Vault Active",
                    message="Your INR and USD wallets are funded and ready for instant transfers or FX conversion.",
                    category="SYSTEM",
                    severity="SUCCESS",
                )
            )

        if diya is not None:
            ben = (
                await db.execute(
                    select(Beneficiary).where(
                        Beneficiary.user_id == aarav.id,
                        Beneficiary.beneficiary_user_id == diya.id,
                    )
                )
            ).scalar_one_or_none()
            if ben is None:
                db.add(
                    Beneficiary(
                        user_id=aarav.id,
                        beneficiary_user_id=diya.id,
                        nickname="Diya (Splitwise & Rent)",
                        is_favorite=True,
                    )
                )


async def seed_demo_data() -> None:
    if get_settings().is_non_dev:
        raise RuntimeError("Refusing to seed predictable demo accounts when APP_ENV is non-development.")
    factory = get_session_factory()
    async with factory() as db:
        existing_admin = (
            await db.execute(select(User).where(User.email == "admin@nexora.dev"))
        ).scalar_one_or_none()
        if existing_admin is not None:
            await _ensure_flagship_demo_extensions(db)
            await db.commit()
            return

        users_spec = [
            ("admin@nexora.dev", "+919000000001", "admin", "Nexora Operations Admin", UserRole.SUPER_ADMIN.value, "Admin@123456"),
            ("aarav@nexora.dev", "+919876543210", "aarav", "Aarav Sharma (User A)", UserRole.CUSTOMER.value, "Demo@123456"),
            ("diya@nexora.dev", "+919876543211", "diya", "Diya Patel (User B)", UserRole.CUSTOMER.value, "Demo@123456"),
            ("merchant@nexora.dev", "+919876543212", "merchant", "Merchant X Owner", UserRole.MERCHANT.value, "Demo@123456"),
        ]

        created: dict[str, User] = {}
        for email, phone, handle, name, role, pwd in users_spec:
            u = User(
                email=email,
                phone=phone,
                pay_handle=handle,
                full_name=name,
                role=role,
                status="ACTIVE",
                email_verified=True,
                phone_verified=True,
            )
            db.add(u)
            await db.flush()
            db.add(UserCredential(user_id=u.id, password_hash=hash_password(pwd), mfa_enabled=False))
            await create_wallet_for_user(db, user_id=u.id, currency="INR", label="Primary", is_default=True)
            created[email] = u

        # Linked simulated bank account & debit card for User A and User B
        db.add(
            PaymentMethod(
                user_id=created["aarav@nexora.dev"].id,
                method_type=PaymentMethodType.BANK_ACCOUNT.value,
                label="HDFC Bank Savings",
                masked_identifier="HDFC •••• 4821",
                provider_token=f"tok_sim_{secrets.token_hex(8)}",
                is_default=True,
            )
        )
        db.add(
            PaymentMethod(
                user_id=created["aarav@nexora.dev"].id,
                method_type=PaymentMethodType.DEBIT_CARD.value,
                label="Visa Debit Card",
                masked_identifier="VISA •••• 9012",
                provider_token=f"tok_sim_{secrets.token_hex(8)}",
                is_default=False,
            )
        )
        db.add(
            PaymentMethod(
                user_id=created["diya@nexora.dev"].id,
                method_type=PaymentMethodType.BANK_ACCOUNT.value,
                label="ICICI Bank Current",
                masked_identifier="ICICI •••• 7731",
                provider_token=f"tok_sim_{secrets.token_hex(8)}",
                is_default=True,
            )
        )

        # Register Merchant X ("Nexora Commerce Store") & active QR payment link
        merch_owner = created["merchant@nexora.dev"]
        merch_wallet = await get_default_wallet_for_user(db, user_id=merch_owner.id, currency="INR")
        merchant_x = Merchant(
            owner_user_id=merch_owner.id,
            wallet_id=merch_wallet.id,
            merchant_code="MRC-NEXORA01",
            business_name="Merchant X — Nexora Electronics",
            category="MERCHANT_RETAIL",
            status="ACTIVE",
        )
        db.add(merchant_x)
        await db.flush()
        db.add(
            MerchantPaymentLink(
                merchant_id=merchant_x.id,
                reference="MPL-NEXORACAFE",
                amount_minor=45_000,
                currency="INR",
                description="Smart Desk Lamp & USB-C Hub",
                qr_payload="nxpay://pay?mc=MRC-NEXORA01&ref=MPL-NEXORACAFE&cu=INR&am=45000",
                status="ACTIVE",
            )
        )

        # Multi-currency USD wallet + saved favorite beneficiaries for User A
        usd_a = await create_wallet_for_user(
            db,
            user_id=created["aarav@nexora.dev"].id,
            currency="USD",
            label="Global USD Vault",
            is_default=False,
        )
        usd_a_avail, _ = await get_wallet_accounts(db, usd_a.id)
        sys_usd_a = await ensure_system_accounts(db, "USD", shard_key=usd_a.id)
        await post_double_entry_transaction(
            db,
            tx_type=TransactionType.FUNDING,
            status=TransactionStatus.SUCCEEDED,
            currency="USD",
            amount_minor=25_000,
            legs=[
                LedgerLeg(
                    account_id=sys_usd_a[LedgerAccountType.SYSTEM_EXTERNAL_FUNDING].id,
                    entry_type=EntryType.DEBIT,
                    amount_minor=25_000,
                    description="Demo seed USD funding",
                ),
                LedgerLeg(
                    account_id=usd_a_avail.id,
                    entry_type=EntryType.CREDIT,
                    amount_minor=25_000,
                    description="Initial USD vault balance $250.00",
                ),
            ],
            initiator_user_id=created["aarav@nexora.dev"].id,
            destination_wallet_id=usd_a.id,
            category="FUNDING",
            description="Initial USD multi-currency vault opening balance",
        )
        db.add(
            Beneficiary(
                user_id=created["aarav@nexora.dev"].id,
                beneficiary_user_id=created["diya@nexora.dev"].id,
                nickname="Diya (Splitwise & Rent)",
                is_favorite=True,
            )
        )
        db.add(
            Notification(
                user_id=created["aarav@nexora.dev"].id,
                title="Multi-Currency Vault Active",
                message="Your INR and USD wallets are funded and ready for instant transfers or FX conversion.",
                category="SYSTEM",
                severity="SUCCESS",
            )
        )

        # Initial starting balances matching Blueprint Section 29 Scenario:
        # User A: ₹10,000 (1,000,000 paise), User B: ₹3,000 (300,000 paise), Merchant X: ₹0
        w_a = await get_default_wallet_for_user(db, user_id=created["aarav@nexora.dev"].id, currency="INR")
        w_a_avail, _ = await get_wallet_accounts(db, w_a.id)
        sys_a = await ensure_system_accounts(db, "INR", shard_key=w_a.id)
        await post_double_entry_transaction(
            db,
            tx_type=TransactionType.FUNDING,
            status=TransactionStatus.SUCCEEDED,
            currency="INR",
            amount_minor=1_000_000,
            legs=[
                LedgerLeg(
                    account_id=sys_a[LedgerAccountType.SYSTEM_EXTERNAL_FUNDING].id,
                    entry_type=EntryType.DEBIT,
                    amount_minor=1_000_000,
                    description="Demo seed funding",
                ),
                LedgerLeg(
                    account_id=w_a_avail.id,
                    entry_type=EntryType.CREDIT,
                    amount_minor=1_000_000,
                    description="Initial balance ₹10,000",
                ),
            ],
            initiator_user_id=created["aarav@nexora.dev"].id,
            destination_wallet_id=w_a.id,
            category="FUNDING",
            description="Initial verified opening balance",
        )

        w_b = await get_default_wallet_for_user(db, user_id=created["diya@nexora.dev"].id, currency="INR")
        w_b_avail, _ = await get_wallet_accounts(db, w_b.id)
        sys_b = await ensure_system_accounts(db, "INR", shard_key=w_b.id)
        await post_double_entry_transaction(
            db,
            tx_type=TransactionType.FUNDING,
            status=TransactionStatus.SUCCEEDED,
            currency="INR",
            amount_minor=300_000,
            legs=[
                LedgerLeg(
                    account_id=sys_b[LedgerAccountType.SYSTEM_EXTERNAL_FUNDING].id,
                    entry_type=EntryType.DEBIT,
                    amount_minor=300_000,
                    description="Demo seed funding",
                ),
                LedgerLeg(
                    account_id=w_b_avail.id,
                    entry_type=EntryType.CREDIT,
                    amount_minor=300_000,
                    description="Initial balance ₹3,000",
                ),
            ],
            initiator_user_id=created["diya@nexora.dev"].id,
            destination_wallet_id=w_b.id,
            category="FUNDING",
            description="Initial verified opening balance",
        )

        await db.commit()


if __name__ == "__main__":
    async def _main() -> None:
        try:
            await seed_demo_data()
            print("Seed completed successfully.")
        finally:
            await dispose_database()

    asyncio.run(_main())
