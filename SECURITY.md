# Security Policy

## Scope Notice
**NexaPay** (powered by the **Nexora** double-entry ledger engine) is a production-inspired engineering reference and capstone digital wallet platform that operates exclusively against a **simulated external payment provider (`SimulatorProviderAdapter`)** and simulated OTP dispatch. It does **not** connect to live banking rails, card networks, UPI processors, or hold real customer funds.

## Supported Versions
Only the latest commit on the `main` branch receives security hardening fixes and dependency updates.

## Reporting a Vulnerability
Please report suspected security flaws confidentially via GitHub Security Advisories on `deeptivarsha7/digital-payment-wallet-engine` rather than opening a public issue with exploit details. Include steps to reproduce, affected files/endpoints, and potential impact.

## Implemented Hardening Baseline
Detailed architectural security controls and threat mitigations are documented in [docs/THREAT_MODEL.md](docs/THREAT_MODEL.md) and [docs/security/SECURITY.md](docs/security/SECURITY.md).
