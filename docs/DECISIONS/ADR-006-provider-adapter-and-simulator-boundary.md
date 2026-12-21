# ADR-006: Payment Provider Adapter Boundary and Simulator Fail-Closed Gate

## Status
Accepted

## Context
NexaPay provides realistic external funding, bank payout settlement, webhook delivery, and delayed/timeout failure simulation for engineering demonstration without connecting to live banking or card schemes. Allowing client-selected simulation modes (`SUCCESS`, `FAIL`, `DELAYED`, `TIMEOUT`, `UNKNOWN`) in non-development deployments or presenting simulated bank accounts as live verified bank rails creates severe operational and compliance hazards.

## Decision
- External gateway interactions flow exclusively through the abstract `PaymentProviderAdapter` boundary (`modules/provider_sim/base.py`), implemented locally by `SimulatorProviderAdapter`.
- `Settings.is_provider_simulator_enabled` returns `False` whenever `app_env` is outside `{development, dev, local, test}`.
- When the simulator is disabled and `live_provider_configured=False` (default outside development), `/funding` and `/withdrawals` fail closed immediately with `HTTP 403 (LIVE_PROVIDER_NOT_CONFIGURED)`.
- Even when `live_provider_configured=True` outside development, synthetic `tok_sim_*` methods and client `sim_mode` overrides are rejected (`422` / `403`), `/provider/simulate-webhook` is disabled (`403 PROVIDER_SIMULATOR_DISABLED`), and payouts require verified contact information (`email_verified` or `phone_verified`).
- The React UI renders a persistent **SIMULATED RAIL MODE** disclosure banner, marks virtual payment methods as `SIMULATED` (`verification_status`), and labels FX conversion rates as reference/simulated rates.

## Consequences
- Demo functionality remains rich and deterministic in local development and E2E suites while non-development deployments can never mint virtual money via simulator flags.
- Real bank/PSP integrations remain isolated behind new certified `PaymentProviderAdapter` implementations in a future live-rail programme.
