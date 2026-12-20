"""Domain-level PostingTemplate invariants validating ledger legs match transaction header and type."""

import uuid

from nexora.core.enums import (
    EntryType,
    LedgerAccountType,
    TransactionStatus,
    TransactionType,
)
from nexora.core.exceptions import LedgerInvariantError
from nexora.modules.account.models import LedgerAccount
from nexora.modules.ledger.models import LedgerTransaction


def validate_posting_template(
    *,
    tx_type: TransactionType,
    status: TransactionStatus,
    amount_minor: int,
    fee_minor: int,
    source_wallet_id: uuid.UUID | None,
    destination_wallet_id: uuid.UUID | None,
    related_transaction_id: uuid.UUID | None,
    leg_pairs: list[tuple[LedgerAccount, EntryType, int]],
    existing_transaction: LedgerTransaction | None = None,
) -> None:
    """
    Verify balanced ledger legs mathematically match header amount/fee AND adhere to
    transaction-type-specific double-entry posting templates.
    """
    if fee_minor < 0:
        raise LedgerInvariantError("Fee minor amount cannot be negative.")

    expected_total = amount_minor + fee_minor
    total_debit = sum(amt for _, et, amt in leg_pairs if et == EntryType.DEBIT)
    total_credit = sum(amt for _, et, amt in leg_pairs if et == EntryType.CREDIT)

    if total_debit != total_credit or total_debit != expected_total:
        raise LedgerInvariantError(
            "Ledger entry totals must equal transaction header principal + fee.",
            details={
                "tx_type": tx_type.value,
                "expected_total": expected_total,
                "total_debit": total_debit,
                "total_credit": total_credit,
            },
        )

    debit_types = {acct.account_type for acct, et, _ in leg_pairs if et == EntryType.DEBIT}
    credit_types = {acct.account_type for acct, et, _ in leg_pairs if et == EntryType.CREDIT}

    if tx_type == TransactionType.FUNDING:
        if LedgerAccountType.SYSTEM_EXTERNAL_FUNDING.value not in debit_types:
            raise LedgerInvariantError("FUNDING must debit SYSTEM_EXTERNAL_FUNDING.")
        if LedgerAccountType.WALLET_AVAILABLE.value not in credit_types:
            raise LedgerInvariantError("FUNDING must credit WALLET_AVAILABLE.")
        if destination_wallet_id is not None:
            dest_wallets = {
                acct.wallet_id
                for acct, et, _ in leg_pairs
                if et == EntryType.CREDIT and acct.account_type == LedgerAccountType.WALLET_AVAILABLE.value
            }
            if dest_wallets != {destination_wallet_id}:
                raise LedgerInvariantError("FUNDING credit leg must target destination_wallet_id.")

    elif tx_type == TransactionType.TRANSFER:
        if source_wallet_id is None or destination_wallet_id is None or source_wallet_id == destination_wallet_id:
            raise LedgerInvariantError("TRANSFER requires distinct source_wallet_id and destination_wallet_id.")
        src_wallets = {
            acct.wallet_id
            for acct, et, _ in leg_pairs
            if et == EntryType.DEBIT and acct.account_type == LedgerAccountType.WALLET_AVAILABLE.value
        }
        dest_wallets = {
            acct.wallet_id
            for acct, et, _ in leg_pairs
            if et == EntryType.CREDIT and acct.account_type == LedgerAccountType.WALLET_AVAILABLE.value
        }
        if src_wallets != {source_wallet_id} or dest_wallets != {destination_wallet_id}:
            raise LedgerInvariantError("TRANSFER legs must match source and destination available wallets.")

    elif tx_type == TransactionType.WITHDRAWAL:
        if source_wallet_id is None:
            raise LedgerInvariantError("WITHDRAWAL requires source_wallet_id.")
        if existing_transaction is None:
            if LedgerAccountType.WALLET_AVAILABLE.value not in debit_types or LedgerAccountType.WALLET_HELD.value not in credit_types:
                raise LedgerInvariantError("Initial WITHDRAWAL hold must debit WALLET_AVAILABLE and credit WALLET_HELD.")
        elif status == TransactionStatus.SUCCEEDED:
            if LedgerAccountType.WALLET_HELD.value not in debit_types or LedgerAccountType.SYSTEM_EXTERNAL_WITHDRAWAL.value not in credit_types:
                raise LedgerInvariantError("Settled WITHDRAWAL must debit WALLET_HELD and credit SYSTEM_EXTERNAL_WITHDRAWAL.")
        elif status == TransactionStatus.FAILED:
            if LedgerAccountType.WALLET_HELD.value not in debit_types or LedgerAccountType.WALLET_AVAILABLE.value not in credit_types:
                raise LedgerInvariantError("Failed WITHDRAWAL release must debit WALLET_HELD and credit WALLET_AVAILABLE.")

    elif tx_type == TransactionType.MERCHANT_PAYMENT:
        if source_wallet_id is None or destination_wallet_id is None:
            raise LedgerInvariantError("MERCHANT_PAYMENT requires payer and merchant wallet IDs.")
        if LedgerAccountType.WALLET_AVAILABLE.value not in debit_types or LedgerAccountType.WALLET_AVAILABLE.value not in credit_types:
            raise LedgerInvariantError("MERCHANT_PAYMENT must debit payer WALLET_AVAILABLE and credit merchant WALLET_AVAILABLE.")

    elif tx_type == TransactionType.MERCHANT_SETTLEMENT:
        if LedgerAccountType.WALLET_AVAILABLE.value not in debit_types or LedgerAccountType.SYSTEM_SETTLEMENT_CLEARING.value not in credit_types:
            raise LedgerInvariantError("MERCHANT_SETTLEMENT must debit WALLET_AVAILABLE and credit SYSTEM_SETTLEMENT_CLEARING.")

    elif tx_type in (TransactionType.REFUND, TransactionType.REVERSAL):
        if related_transaction_id is None:
            raise LedgerInvariantError(f"{tx_type.value} must reference related_transaction_id.")
        if LedgerAccountType.WALLET_AVAILABLE.value not in debit_types or LedgerAccountType.WALLET_AVAILABLE.value not in credit_types:
            raise LedgerInvariantError(f"{tx_type.value} must debit and credit WALLET_AVAILABLE accounts.")
