"""Domain-level PostingTemplate invariants validating every leg, fee account, wallet identity, and phase."""

import uuid

from nexora.core.enums import (
    EntryType,
    LedgerAccountType,
    PostingPhase,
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
) -> PostingPhase:
    """
    Verify balanced ledger legs mathematically match header amount/fee AND strictly enforce
    per-transaction-type leg ownership, fee allocation, and posting phase rules.
    Returns the validated `PostingPhase` for the transaction's `LedgerPostingBatch`.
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

    # Fee-revenue leg integrity invariant across every transaction type
    fee_credits = sum(
        amt
        for acct, et, amt in leg_pairs
        if et == EntryType.CREDIT and acct.account_type == LedgerAccountType.SYSTEM_FEE_REVENUE.value
    )
    fee_debits = sum(
        amt
        for acct, et, amt in leg_pairs
        if et == EntryType.DEBIT and acct.account_type == LedgerAccountType.SYSTEM_FEE_REVENUE.value
    )
    if fee_debits != 0 and tx_type not in (TransactionType.REFUND, TransactionType.REVERSAL):
        raise LedgerInvariantError("Non-reversal transactions cannot debit SYSTEM_FEE_REVENUE.")
    if fee_credits != fee_minor:
        raise LedgerInvariantError(
            "Fee revenue ledger credits must exactly match header fee_minor.",
            details={"fee_minor": fee_minor, "fee_credits": fee_credits},
        )

    debit_legs = [(acct, amt) for acct, et, amt in leg_pairs if et == EntryType.DEBIT]
    credit_legs = [(acct, amt) for acct, et, amt in leg_pairs if et == EntryType.CREDIT]

    if tx_type == TransactionType.FUNDING:
        if destination_wallet_id is None:
            raise LedgerInvariantError("FUNDING requires destination_wallet_id.")
        if any(acct.account_type != LedgerAccountType.SYSTEM_EXTERNAL_FUNDING.value for acct, _ in debit_legs):
            raise LedgerInvariantError("FUNDING debit legs must exclusively use SYSTEM_EXTERNAL_FUNDING.")
        principal_credits = [
            (acct, amt)
            for acct, amt in credit_legs
            if acct.account_type != LedgerAccountType.SYSTEM_FEE_REVENUE.value
        ]
        if not principal_credits or any(
            acct.account_type != LedgerAccountType.WALLET_AVAILABLE.value
            or acct.wallet_id != destination_wallet_id
            for acct, _ in principal_credits
        ):
            raise LedgerInvariantError("FUNDING principal credit leg must target destination_wallet_id WALLET_AVAILABLE.")
        if sum(amt for _, amt in principal_credits) != amount_minor:
            raise LedgerInvariantError("FUNDING wallet credit must match principal amount_minor.")
        return PostingPhase.CREDIT

    if tx_type == TransactionType.TRANSFER:
        if source_wallet_id is None or destination_wallet_id is None or source_wallet_id == destination_wallet_id:
            raise LedgerInvariantError("TRANSFER requires distinct source_wallet_id and destination_wallet_id.")
        if any(
            acct.account_type != LedgerAccountType.WALLET_AVAILABLE.value or acct.wallet_id != source_wallet_id
            for acct, _ in debit_legs
        ):
            raise LedgerInvariantError("TRANSFER debit legs must exclusively target source_wallet_id WALLET_AVAILABLE.")
        principal_credits = [
            (acct, amt)
            for acct, amt in credit_legs
            if acct.account_type != LedgerAccountType.SYSTEM_FEE_REVENUE.value
        ]
        if not principal_credits or any(
            acct.account_type != LedgerAccountType.WALLET_AVAILABLE.value
            or acct.wallet_id != destination_wallet_id
            for acct, _ in principal_credits
        ):
            raise LedgerInvariantError(
                "TRANSFER principal credit leg must target destination_wallet_id WALLET_AVAILABLE."
            )
        if sum(amt for _, amt in principal_credits) != amount_minor:
            raise LedgerInvariantError("TRANSFER credit must equal principal amount_minor.")
        return PostingPhase.TRANSFER

    if tx_type == TransactionType.WITHDRAWAL:
        if source_wallet_id is None:
            raise LedgerInvariantError("WITHDRAWAL requires source_wallet_id.")
        if fee_minor != 0:
            raise LedgerInvariantError("WITHDRAWAL hold/settlement phases must keep fee_minor == 0.")
        if existing_transaction is None:
            if any(
                acct.account_type != LedgerAccountType.WALLET_AVAILABLE.value or acct.wallet_id != source_wallet_id
                for acct, _ in debit_legs
            ) or any(
                acct.account_type != LedgerAccountType.WALLET_HELD.value or acct.wallet_id != source_wallet_id
                for acct, _ in credit_legs
            ):
                raise LedgerInvariantError(
                    "WITHDRAWAL HOLD must debit source WALLET_AVAILABLE and credit source WALLET_HELD."
                )
            return PostingPhase.HOLD
        if status == TransactionStatus.SUCCEEDED:
            if any(
                acct.account_type != LedgerAccountType.WALLET_HELD.value or acct.wallet_id != source_wallet_id
                for acct, _ in debit_legs
            ) or any(
                acct.account_type != LedgerAccountType.SYSTEM_EXTERNAL_WITHDRAWAL.value
                for acct, _ in credit_legs
            ):
                raise LedgerInvariantError(
                    "WITHDRAWAL CAPTURE must debit source WALLET_HELD and credit SYSTEM_EXTERNAL_WITHDRAWAL."
                )
            return PostingPhase.CAPTURE
        if status in (TransactionStatus.FAILED, TransactionStatus.CANCELLED):
            if any(
                acct.account_type != LedgerAccountType.WALLET_HELD.value or acct.wallet_id != source_wallet_id
                for acct, _ in debit_legs
            ) or any(
                acct.account_type != LedgerAccountType.WALLET_AVAILABLE.value or acct.wallet_id != source_wallet_id
                for acct, _ in credit_legs
            ):
                raise LedgerInvariantError(
                    "WITHDRAWAL RELEASE must debit source WALLET_HELD and credit source WALLET_AVAILABLE."
                )
            return PostingPhase.RELEASE
        raise LedgerInvariantError(f"Unsupported WITHDRAWAL posting status '{status.value}'.")

    if tx_type == TransactionType.MERCHANT_PAYMENT:
        if source_wallet_id is None or destination_wallet_id is None or source_wallet_id == destination_wallet_id:
            raise LedgerInvariantError("MERCHANT_PAYMENT requires distinct payer and merchant wallet IDs.")
        if any(
            acct.account_type != LedgerAccountType.WALLET_AVAILABLE.value or acct.wallet_id != source_wallet_id
            for acct, _ in debit_legs
        ):
            raise LedgerInvariantError("MERCHANT_PAYMENT debit must target payer WALLET_AVAILABLE.")
        principal_credits = [
            (acct, amt)
            for acct, amt in credit_legs
            if acct.account_type != LedgerAccountType.SYSTEM_FEE_REVENUE.value
        ]
        if not principal_credits or any(
            acct.account_type != LedgerAccountType.WALLET_AVAILABLE.value
            or acct.wallet_id != destination_wallet_id
            for acct, _ in principal_credits
        ):
            raise LedgerInvariantError("MERCHANT_PAYMENT credit must target merchant WALLET_AVAILABLE.")
        if sum(amt for _, amt in principal_credits) != amount_minor:
            raise LedgerInvariantError("MERCHANT_PAYMENT merchant credit must equal principal amount_minor.")
        return PostingPhase.PAYMENT

    if tx_type == TransactionType.MERCHANT_SETTLEMENT:
        if source_wallet_id is None:
            raise LedgerInvariantError("MERCHANT_SETTLEMENT requires merchant source_wallet_id.")
        if any(
            acct.account_type != LedgerAccountType.WALLET_AVAILABLE.value or acct.wallet_id != source_wallet_id
            for acct, _ in debit_legs
        ):
            raise LedgerInvariantError("MERCHANT_SETTLEMENT must debit merchant WALLET_AVAILABLE.")
        principal_credits = [
            (acct, amt)
            for acct, amt in credit_legs
            if acct.account_type != LedgerAccountType.SYSTEM_FEE_REVENUE.value
        ]
        if not principal_credits or any(
            acct.account_type != LedgerAccountType.SYSTEM_SETTLEMENT_CLEARING.value
            for acct, _ in principal_credits
        ):
            raise LedgerInvariantError("MERCHANT_SETTLEMENT must credit SYSTEM_SETTLEMENT_CLEARING.")
        if sum(amt for _, amt in principal_credits) != amount_minor:
            raise LedgerInvariantError("MERCHANT_SETTLEMENT clearing credit must equal principal amount_minor.")
        return PostingPhase.SETTLEMENT

    if tx_type in (TransactionType.REFUND, TransactionType.REVERSAL):
        if related_transaction_id is None:
            raise LedgerInvariantError(f"{tx_type.value} must reference related_transaction_id.")
        if source_wallet_id is None or destination_wallet_id is None or source_wallet_id == destination_wallet_id:
            raise LedgerInvariantError(
                f"{tx_type.value} requires distinct source_wallet_id (debited) and destination_wallet_id (credited)."
            )
        if any(
            acct.account_type != LedgerAccountType.WALLET_AVAILABLE.value or acct.wallet_id != source_wallet_id
            for acct, _ in debit_legs
        ):
            raise LedgerInvariantError(f"{tx_type.value} debit must target refund source_wallet_id WALLET_AVAILABLE.")
        if any(
            acct.account_type != LedgerAccountType.WALLET_AVAILABLE.value or acct.wallet_id != destination_wallet_id
            for acct, _ in credit_legs
        ):
            raise LedgerInvariantError(
                f"{tx_type.value} credit must target refund destination_wallet_id WALLET_AVAILABLE."
            )
        return PostingPhase.REFUND if tx_type == TransactionType.REFUND else PostingPhase.REVERSAL

    if tx_type == TransactionType.FX_SELL:
        if source_wallet_id is None:
            raise LedgerInvariantError("FX_SELL requires source_wallet_id.")
        if any(
            acct.account_type != LedgerAccountType.WALLET_AVAILABLE.value or acct.wallet_id != source_wallet_id
            for acct, _ in debit_legs
        ):
            raise LedgerInvariantError("FX_SELL debit must target source_wallet_id WALLET_AVAILABLE.")
        principal_credits = [
            (acct, amt)
            for acct, amt in credit_legs
            if acct.account_type != LedgerAccountType.SYSTEM_FEE_REVENUE.value
        ]
        if not principal_credits or any(
            acct.account_type != LedgerAccountType.SYSTEM_FX_LIQUIDITY.value
            for acct, _ in principal_credits
        ):
            raise LedgerInvariantError("FX_SELL principal credit must target SYSTEM_FX_LIQUIDITY.")
        if sum(amt for _, amt in principal_credits) != amount_minor:
            raise LedgerInvariantError("FX_SELL liquidity credit must equal principal amount_minor.")
        return PostingPhase.FX_SELL

    if tx_type == TransactionType.FX_BUY:
        if destination_wallet_id is None or related_transaction_id is None:
            raise LedgerInvariantError("FX_BUY requires destination_wallet_id and related_transaction_id.")
        if fee_minor != 0:
            raise LedgerInvariantError("FX_BUY must keep fee_minor == 0.")
        if any(
            acct.account_type != LedgerAccountType.SYSTEM_FX_LIQUIDITY.value
            for acct, _ in debit_legs
        ):
            raise LedgerInvariantError("FX_BUY debit must target SYSTEM_FX_LIQUIDITY.")
        if any(
            acct.account_type != LedgerAccountType.WALLET_AVAILABLE.value
            or acct.wallet_id != destination_wallet_id
            for acct, _ in credit_legs
        ):
            raise LedgerInvariantError("FX_BUY credit must target destination_wallet_id WALLET_AVAILABLE.")
        return PostingPhase.FX_BUY

    if tx_type == TransactionType.HOLD:
        if source_wallet_id is None:
            raise LedgerInvariantError("HOLD requires source_wallet_id.")
        if fee_minor != 0:
            raise LedgerInvariantError("HOLD phase must keep fee_minor == 0.")
        if any(
            acct.account_type != LedgerAccountType.WALLET_AVAILABLE.value or acct.wallet_id != source_wallet_id
            for acct, _ in debit_legs
        ) or any(
            acct.account_type != LedgerAccountType.WALLET_HELD.value or acct.wallet_id != source_wallet_id
            for acct, _ in credit_legs
        ):
            raise LedgerInvariantError("HOLD must debit source WALLET_AVAILABLE and credit source WALLET_HELD.")
        return PostingPhase.HOLD

    if tx_type == TransactionType.HOLD_CAPTURE:
        if (
            related_transaction_id is None
            or source_wallet_id is None
            or destination_wallet_id is None
            or source_wallet_id == destination_wallet_id
        ):
            raise LedgerInvariantError("HOLD_CAPTURE requires related authorization TX and distinct wallets.")
        if any(
            acct.account_type != LedgerAccountType.WALLET_HELD.value or acct.wallet_id != source_wallet_id
            for acct, _ in debit_legs
        ):
            raise LedgerInvariantError("HOLD_CAPTURE must debit source WALLET_HELD.")
        principal_credits = [
            (acct, amt)
            for acct, amt in credit_legs
            if acct.account_type != LedgerAccountType.SYSTEM_FEE_REVENUE.value
        ]
        if not principal_credits or any(
            acct.account_type != LedgerAccountType.WALLET_AVAILABLE.value
            or acct.wallet_id != destination_wallet_id
            for acct, _ in principal_credits
        ):
            raise LedgerInvariantError("HOLD_CAPTURE principal credit must target destination WALLET_AVAILABLE.")
        if sum(amt for _, amt in principal_credits) != amount_minor:
            raise LedgerInvariantError("HOLD_CAPTURE credit must match net principal amount_minor.")
        return PostingPhase.CAPTURE

    if tx_type == TransactionType.HOLD_RELEASE:
        if related_transaction_id is None or source_wallet_id is None:
            raise LedgerInvariantError("HOLD_RELEASE requires related authorization TX and source_wallet_id.")
        if fee_minor != 0:
            raise LedgerInvariantError("HOLD_RELEASE must keep fee_minor == 0.")
        if any(
            acct.account_type != LedgerAccountType.WALLET_HELD.value or acct.wallet_id != source_wallet_id
            for acct, _ in debit_legs
        ) or any(
            acct.account_type != LedgerAccountType.WALLET_AVAILABLE.value or acct.wallet_id != source_wallet_id
            for acct, _ in credit_legs
        ):
            raise LedgerInvariantError("HOLD_RELEASE must debit source WALLET_HELD and credit source WALLET_AVAILABLE.")
        return PostingPhase.RELEASE

    if tx_type == TransactionType.ADJUSTMENT:
        if fee_minor != 0:
            raise LedgerInvariantError("ADJUSTMENT must keep fee_minor == 0.")
        is_credit_adj = (
            destination_wallet_id is not None
            and all(acct.account_type == LedgerAccountType.SYSTEM_ADJUSTMENT.value for acct, _ in debit_legs)
            and all(
                acct.account_type == LedgerAccountType.WALLET_AVAILABLE.value
                and acct.wallet_id == destination_wallet_id
                for acct, _ in credit_legs
            )
        )
        is_debit_adj = (
            source_wallet_id is not None
            and all(
                acct.account_type == LedgerAccountType.WALLET_AVAILABLE.value and acct.wallet_id == source_wallet_id
                for acct, _ in debit_legs
            )
            and all(acct.account_type == LedgerAccountType.SYSTEM_ADJUSTMENT.value for acct, _ in credit_legs)
        )
        if not (is_credit_adj or is_debit_adj):
            raise LedgerInvariantError(
                "ADJUSTMENT must move funds strictly between SYSTEM_ADJUSTMENT and target WALLET_AVAILABLE."
            )
        return PostingPhase.ADJUSTMENT

    raise LedgerInvariantError(f"Unsupported transaction type '{tx_type.value}' for double-entry posting.")
