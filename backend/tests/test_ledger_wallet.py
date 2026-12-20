"""PostgreSQL ledger invariants: double-entry deferred trigger, immutability trigger, multi-currency."""
import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from nexora.core.database import get_session_factory
from nexora.core.enums import EntryType, LedgerAccountType, PostingPhase, TransactionStatus, TransactionType
from nexora.modules.ledger.models import LedgerEntry, LedgerPostingBatch, LedgerTransaction
from nexora.modules.ledger.service import (
    ensure_system_accounts,
    get_wallet_accounts,
    verify_account_ledger_integrity,
)
from tests.conftest import fund_wallet_instant, register_and_login


@pytest.mark.asyncio
async def test_postgres_enforces_balanced_and_immutable_ledger(client: AsyncClient):
    u = await register_and_login(
        client, email="ledger.test@nexora.dev", phone="+919222222221", full_name="Ledger User"
    )
    await fund_wallet_instant(client, token=u["access_token"], amount_minor=500000)

    verify = await client.get(
        f"/api/v1/wallets/{u['default_wallet_id']}/verify-ledger",
        headers={"Authorization": f"Bearer {u['access_token']}"},
    )
    assert verify.status_code == 200
    assert verify.json()["all_accounts_consistent"] is True

    jpy_w = await client.post(
        "/api/v1/wallets",
        headers={"Authorization": f"Bearer {u['access_token']}"},
        json={"currency": "JPY", "label": "Travel Yen"},
    )
    assert jpy_w.status_code == 201
    assert jpy_w.json()["currency"] == "JPY"

    factory = get_session_factory()
    async with factory() as db:
        avail, held = await get_wallet_accounts(db, uuid.UUID(u["default_wallet_id"]))
        bad_tx = LedgerTransaction(
            reference=f"BAD-{uuid.uuid4().hex[:8]}",
            tx_type=TransactionType.ADJUSTMENT.value,
            status=TransactionStatus.SUCCEEDED.value,
            currency="INR",
            amount_minor=1000,
        )
        db.add(bad_tx)
        await db.flush()
        bad_batch = LedgerPostingBatch(
            transaction_id=bad_tx.id,
            posting_phase=PostingPhase.ADJUSTMENT.value,
            batch_sequence=1,
            principal_minor=1000,
            fee_minor=0,
            currency="INR",
            operation_reference=f"OP-{uuid.uuid4().hex[:8]}",
        )
        db.add(bad_batch)
        await db.flush()
        db.add(
            LedgerEntry(
                transaction_id=bad_tx.id,
                posting_batch_id=bad_batch.id,
                account_id=avail.id,
                entry_type=EntryType.CREDIT.value,
                amount_minor=1000,
                currency="INR",
                balance_after_minor=501000,
            )
        )
        db.add(
            LedgerEntry(
                transaction_id=bad_tx.id,
                posting_batch_id=bad_batch.id,
                account_id=held.id,
                entry_type=EntryType.DEBIT.value,
                amount_minor=500,
                currency="INR",
                balance_after_minor=0,
            )
        )
        with pytest.raises(DBAPIError) as exc_info:
            await db.commit()
        assert "unbalanced" in str(exc_info.value).lower()
        await db.rollback()

    async with factory() as db:
        with pytest.raises(DBAPIError) as upd_exc:
            await db.execute(text("UPDATE ledger_entries SET amount_minor = 999999"))
            await db.commit()
        assert "immutable" in str(upd_exc.value).lower()
        await db.rollback()

        with pytest.raises(DBAPIError) as del_exc:
            await db.execute(text("DELETE FROM ledger_entries"))
            await db.commit()
        assert "immutable" in str(del_exc.value).lower()
        await db.rollback()

    # Empty SUCCEEDED transaction without entries is blocked by deferred DB trigger
    async with factory() as db:
        empty_tx = LedgerTransaction(
            reference=f"EMP-{uuid.uuid4().hex[:8]}",
            tx_type=TransactionType.TRANSFER.value,
            status=TransactionStatus.SUCCEEDED.value,
            currency="INR",
            amount_minor=1000,
        )
        db.add(empty_tx)
        with pytest.raises(DBAPIError) as empty_exc:
            await db.commit()
        assert "must have >= 1 posting batch and >= 2 balanced" in str(empty_exc.value).lower()
        await db.rollback()

    # Cross-currency ledger entry mismatch is blocked by PostgreSQL trigger + normal_balance verification
    async with factory() as db:
        avail, held = await get_wallet_accounts(db, uuid.UUID(u["default_wallet_id"]))
        bad_curr_tx = LedgerTransaction(
            reference=f"CUR-{uuid.uuid4().hex[:8]}",
            tx_type=TransactionType.TRANSFER.value,
            status=TransactionStatus.SUCCEEDED.value,
            currency="USD",
            amount_minor=1000,
        )
        db.add(bad_curr_tx)
        await db.flush()
        bad_curr_batch = LedgerPostingBatch(
            transaction_id=bad_curr_tx.id,
            posting_phase=PostingPhase.TRANSFER.value,
            batch_sequence=1,
            principal_minor=1000,
            fee_minor=0,
            currency="USD",
            operation_reference=f"OP-{uuid.uuid4().hex[:8]}",
        )
        db.add(bad_curr_batch)
        await db.flush()
        db.add(
            LedgerEntry(
                transaction_id=bad_curr_tx.id,
                posting_batch_id=bad_curr_batch.id,
                account_id=avail.id,
                entry_type=EntryType.DEBIT.value,
                amount_minor=1000,
                currency="USD",
                balance_after_minor=0,
            )
        )
        db.add(
            LedgerEntry(
                transaction_id=bad_curr_tx.id,
                posting_batch_id=bad_curr_batch.id,
                account_id=held.id,
                entry_type=EntryType.CREDIT.value,
                amount_minor=1000,
                currency="USD",
                balance_after_minor=1000,
            )
        )
        with pytest.raises(DBAPIError) as cur_exc:
            await db.commit()
        assert "does not match account currency" in str(cur_exc.value).lower()
        await db.rollback()

    # Asset clearing normal_balance=DEBIT produces consistent positive asset projection matching user liability
    async with factory() as db:
        sys_accts = await ensure_system_accounts(db, "INR", shard_key=uuid.UUID(u["default_wallet_id"]))
        ext_fund = sys_accts[LedgerAccountType.SYSTEM_EXTERNAL_FUNDING]
        report = await verify_account_ledger_integrity(db, ext_fund.id)
        assert report["accounting_category"] == "ASSET"
        assert report["normal_balance"] == "DEBIT"
        assert report["projected_balance_minor"] == 500_000
        assert report["is_consistent"] is True

        # Database TRUNCATE trigger protects immutable ledger_entries & audit_logs
        with pytest.raises(DBAPIError) as trunc_exc:
            await db.execute(text("TRUNCATE TABLE ledger_entries"))
            await db.commit()
        assert "truncate is forbidden" in str(trunc_exc.value).lower()
        await db.rollback()

        # Database CHECK constraints reject integer overflow amounts and unsupported currencies
        avail, _ = await get_wallet_accounts(db, uuid.UUID(u["default_wallet_id"]))
        overflow_tx = LedgerTransaction(
            reference=f"OVF-{uuid.uuid4().hex[:8]}",
            tx_type=TransactionType.ADJUSTMENT.value,
            status=TransactionStatus.PENDING.value,
            currency="INR",
            amount_minor=10**14 + 1,
        )
        db.add(overflow_tx)
        with pytest.raises(DBAPIError):
            await db.commit()
        await db.rollback()

        bad_curr_hdr = LedgerTransaction(
            reference=f"ISO-{uuid.uuid4().hex[:8]}",
            tx_type=TransactionType.ADJUSTMENT.value,
            status=TransactionStatus.PENDING.value,
            currency="XYZ",
            amount_minor=100,
        )
        db.add(bad_curr_hdr)
        with pytest.raises(DBAPIError):
            await db.commit()
        await db.rollback()
