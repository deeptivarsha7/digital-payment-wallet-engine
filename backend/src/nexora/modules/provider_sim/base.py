import uuid
from dataclasses import dataclass
from typing import Any, Protocol

from sqlalchemy.ext.asyncio import AsyncSession

from nexora.core.enums import ProviderSimMode


@dataclass(frozen=True)
class ProviderOperationRegistration:
    """Normalized provider registration result returned by any payment provider adapter."""

    provider_name: str
    provider_reference: str
    provider_status: str
    failure_reason: str | None = None


@dataclass(frozen=True)
class ProviderStatusSnapshot:
    """Authoritative remote status snapshot used for reconciliation and UNKNOWN recovery."""

    provider_name: str
    provider_reference: str
    operation_type: str
    internal_transaction_id: uuid.UUID | None
    status: str
    amount_minor: int
    currency: str


class PaymentProviderAdapter(Protocol):
    """
    Domain boundary between NexaPay internal ledger/funding/withdrawal flows and
    an external payment gateway (currently backed by SimulatorProviderAdapter).
    """

    provider_name: str

    async def register_operation(
        self,
        session: AsyncSession,
        *,
        provider_reference: str,
        operation_type: str,
        internal_transaction_id: uuid.UUID,
        amount_minor: int,
        currency: str,
        sim_mode: ProviderSimMode,
    ) -> ProviderOperationRegistration: ...

    async def fetch_status(
        self,
        session: AsyncSession,
        *,
        provider_reference: str,
    ) -> ProviderStatusSnapshot | None: ...

    def verify_signature(self, raw_body: bytes, signature_header: str) -> bool: ...

    def sign_payload(self, payload: dict[str, Any]) -> tuple[bytes, str]: ...
