import React, { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { Activity, CheckCircle2, Download, Play, RefreshCw, RotateCcw, ShieldAlert, Trash2 } from "lucide-react";
import { AppLayout } from "../../components/Layout";
import { StatusBadge } from "../../components/StatusBadge";
import { StepUpModal } from "../../components/StepUpModal";
import { useAuth } from "../../context/AuthContext";
import { apiRequest, ApiError, downloadProtectedFile } from "../../services/api";
import type {
  FeePolicyItem,
  ReconciliationCheckpointItem,
  SupportCaseItem,
  WorkerHeartbeatItem,
} from "../../types";

type AdminTab =
  | "overview"
  | "users"
  | "transactions"
  | "merchants"
  | "risk"
  | "disputes"
  | "fees"
  | "support"
  | "reconciliation"
  | "approvals"
  | "outbox"
  | "workers"
  | "audit";

export const AdminConsolePage: React.FC = () => {
  const { realtimeVersion } = useAuth();
  const [tab, setTab] = useState<AdminTab>("overview");
  const [overview, setOverview] = useState<Record<string, unknown> | null>(null);
  const [users, setUsers] = useState<Array<Record<string, unknown>>>([]);
  const [userSearch, setUserSearch] = useState("");
  const [txs, setTxs] = useState<Array<Record<string, unknown>>>([]);
  const [txFilterStatus, setTxFilterStatus] = useState("");
  const [merchants, setMerchants] = useState<Array<Record<string, unknown>>>([]);
  const [risks, setRisks] = useState<Array<Record<string, unknown>>>([]);
  const [disputes, setDisputes] = useState<Array<Record<string, unknown>>>([]);
  const [refunds, setRefunds] = useState<Array<Record<string, unknown>>>([]);
  const [reconRuns, setReconRuns] = useState<Array<Record<string, unknown>>>([]);
  const [discrepancies, setDiscrepancies] = useState<Array<Record<string, unknown>>>([]);
  const [providerRecords, setProviderRecords] = useState<{
    provider_transactions: Array<Record<string, unknown>>;
    webhook_events: Array<Record<string, unknown>>;
  }>({ provider_transactions: [], webhook_events: [] });
  const [outboxEvents, setOutboxEvents] = useState<Array<Record<string, unknown>>>([]);
  const [outageSim, setOutageSim] = useState(false);
  const [approvals, setApprovals] = useState<Array<Record<string, unknown>>>([]);
  const [auditLogs, setAuditLogs] = useState<Array<Record<string, unknown>>>([]);
  const [txNextCursor, setTxNextCursor] = useState<string | null>(null);
  const [auditNextCursor, setAuditNextCursor] = useState<string | null>(null);
  const [feePolicies, setFeePolicies] = useState<FeePolicyItem[]>([]);
  const [feeOp, setFeeOp] = useState("MERCHANT_PAYMENT");
  const [feeCurr, setFeeCurr] = useState("INR");
  const [feeFlatMinor, setFeeFlatMinor] = useState("0");
  const [feeBps, setFeeBps] = useState("150");
  const [feeDesc, setFeeDesc] = useState("Standard platform fee policy");
  const [reconCheckpoints, setReconCheckpoints] = useState<ReconciliationCheckpointItem[]>([]);
  const [supportCases, setSupportCases] = useState<SupportCaseItem[]>([]);
  const [activeCase, setActiveCase] = useState<SupportCaseItem | null>(null);
  const [supportReply, setSupportReply] = useState("");
  const [supportInternal, setSupportInternal] = useState(false);
  const [workers, setWorkers] = useState<WorkerHeartbeatItem[]>([]);
  const [makerAction, setMakerAction] = useState("MANUAL_ADJUSTMENT");
  const [makerTargetType, setMakerTargetType] = useState("WALLET");
  const [makerTargetId, setMakerTargetId] = useState("");
  const [makerReason, setMakerReason] = useState("");
  const [makerPayloadJson, setMakerPayloadJson] = useState('{"direction":"CREDIT","amount_minor":5000,"currency":"INR"}');
  const [reverseTargetId, setReverseTargetId] = useState<string | null>(null);
  const [reverseReason, setReverseReason] = useState("Admin full transaction reversal");
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [stepUpOpen, setStepUpOpen] = useState(false);
  const [stepUpReasons, setStepUpReasons] = useState<string[]>([]);
  const pendingAdminActionRef = useRef<((token: string) => Promise<void>) | null>(null);

  const runSteppedAdminAction = async (
    action: (stepUpToken?: string) => Promise<void>,
    fallbackMessage: string,
    stepUpToken?: string
  ) => {
    setErr(null);
    setMsg(null);
    try {
      await action(stepUpToken);
      loadAll();
    } catch (e2) {
      if (e2 instanceof ApiError && e2.status === 428) {
        pendingAdminActionRef.current = async (tok: string) => {
          await runSteppedAdminAction(action, fallbackMessage, tok);
        };
        const detailReasons = e2.details?.reason_codes as string[] | undefined;
        setStepUpReasons(detailReasons && detailReasons.length > 0 ? detailReasons : [e2.code || "ADMIN_STEP_UP_REQUIRED"]);
        setStepUpOpen(true);
        return;
      }
      setErr(e2 instanceof ApiError ? e2.message : fallbackMessage);
    }
  };

  const loadAll = async () => {
    try {
      const userUrl = userSearch.trim() ? `/admin/users?q=${encodeURIComponent(userSearch.trim())}` : "/admin/users";
      const txUrl = txFilterStatus ? `/admin/transactions?status=${txFilterStatus}&limit=80` : "/admin/transactions?limit=80";
      const [ov, us, tx, mc, rk, dp, rf, rr, dc, cp, pr, ob, ap, fp, sc, wk, au] = await Promise.all([
        apiRequest<Record<string, unknown>>("/admin/overview"),
        apiRequest<{ items: Array<Record<string, unknown>> }>(userUrl),
        apiRequest<{ items: Array<Record<string, unknown>>; next_cursor?: string | null }>(txUrl),
        apiRequest<{ items: Array<Record<string, unknown>> }>("/merchants"),
        apiRequest<{ items: Array<Record<string, unknown>> }>("/admin/risk-assessments?limit=50"),
        apiRequest<{ items: Array<Record<string, unknown>> }>("/admin/disputes"),
        apiRequest<{ items: Array<Record<string, unknown>> }>("/admin/refunds"),
        apiRequest<{ items: Array<Record<string, unknown>> }>("/admin/reconciliation/runs"),
        apiRequest<{ items: Array<Record<string, unknown>> }>("/admin/reconciliation/discrepancies"),
        apiRequest<{ items: ReconciliationCheckpointItem[] }>("/admin/reconciliation/checkpoints").catch(() => ({ items: [] })),
        apiRequest<{
          provider_transactions: Array<Record<string, unknown>>;
          webhook_events: Array<Record<string, unknown>>;
        }>("/admin/provider-simulator/records").catch(() => ({
          provider_transactions: [],
          webhook_events: [],
        })),
        apiRequest<{ simulate_kafka_outage: boolean; items: Array<Record<string, unknown>> }>("/admin/outbox"),
        apiRequest<{ items: Array<Record<string, unknown>> }>("/admin/approvals").catch(() => ({ items: [] })),
        apiRequest<{ items: FeePolicyItem[] }>("/admin/fee-policies").catch(() => ({ items: [] })),
        apiRequest<{ items: SupportCaseItem[] }>("/admin/support/cases").catch(() => ({ items: [] })),
        apiRequest<{ items: WorkerHeartbeatItem[] }>("/admin/workers").catch(() => ({ items: [] })),
        apiRequest<{ items: Array<Record<string, unknown>>; next_cursor?: string | null }>("/admin/audit-logs?limit=60"),
      ]);
      setOverview(ov);
      setUsers(us.items);
      setTxs(tx.items);
      setTxNextCursor(tx.next_cursor ?? null);
      setMerchants(mc.items);
      setRisks(rk.items);
      setDisputes(dp.items);
      setRefunds(rf.items);
      setReconRuns(rr.items);
      setDiscrepancies(dc.items);
      setReconCheckpoints(cp.items);
      setProviderRecords(pr);
      setOutboxEvents(ob.items);
      setOutageSim(ob.simulate_kafka_outage);
      setApprovals(ap.items);
      setFeePolicies(fp.items);
      setSupportCases(sc.items);
      setWorkers(wk.items);
      setAuditLogs(au.items);
      setAuditNextCursor(au.next_cursor ?? null);
    } catch (e2) {
      setErr(e2 instanceof ApiError ? e2.message : "Failed to load admin telemetry.");
    }
  };

  useEffect(() => {
    loadAll();
  }, [txFilterStatus, realtimeVersion]);

  const setWalletStatus = (walletId: string, status: string) =>
    runSteppedAdminAction(async (stepUpToken) => {
      await apiRequest(`/admin/wallets/${walletId}/status`, {
        method: "POST",
        stepUpToken,
        body: { status, reason: `Admin set wallet status to ${status}` },
      });
      setMsg(`Wallet status updated to ${status} and audited.`);
    }, "Failed to update wallet.");

  const setUserRole = (userId: string, role: string) =>
    runSteppedAdminAction(async (stepUpToken) => {
      await apiRequest(`/admin/users/${userId}/role`, {
        method: "POST",
        stepUpToken,
        body: { role, reason: `Admin updated role to ${role}` },
      });
      setMsg(`Updated user role to ${role}.`);
    }, "Role update failed.");

  const setUserKyc = (userId: string, kycTier: string) =>
    runSteppedAdminAction(async (stepUpToken) => {
      await apiRequest(`/admin/users/${userId}/kyc`, {
        method: "POST",
        stepUpToken,
        body: { kyc_tier: kycTier, reason: `Admin verified KYC tier ${kycTier}` },
      });
      setMsg(`Updated user KYC tier to ${kycTier}.`);
    }, "KYC update failed.");

  const setMerchantStatus = (merchantId: string, status: string) =>
    runSteppedAdminAction(async (stepUpToken) => {
      await apiRequest(`/admin/merchants/${merchantId}/status`, {
        method: "POST",
        stepUpToken,
        body: { status, reason: `Admin set merchant status to ${status}` },
      });
      setMsg(`Merchant status set to ${status}.`);
    }, "Merchant update failed.");

  const triggerRecon = () =>
    runSteppedAdminAction(async (stepUpToken) => {
      const res = await apiRequest<Record<string, unknown>>("/admin/reconciliation/run", {
        method: "POST",
        stepUpToken,
      });
      setMsg(
        `Reconciliation checked ${String(res.total_checked)} records (Open discrepancies: ${String(res.open_discrepancies)}).`
      );
    }, "Reconciliation failed.");

  const recoverDiscrepancy = (id: string, action: "RECOVER" | "IGNORE" | "ESCALATE") =>
    runSteppedAdminAction(async (stepUpToken) => {
      const res = await apiRequest<Record<string, unknown>>(`/admin/reconciliation/discrepancies/${id}/resolve`, {
        method: "POST",
        stepUpToken,
        body: { action, note: `Admin controlled ${action} from Reconciliation Console` },
      });
      setMsg(`Discrepancy resolved: ${String(res.resolution_status)}`);
    }, "Recovery failed.");

  const resolveDispute = (id: string, resolution: "UNDER_REVIEW" | "RESOLVED_REFUNDED" | "RESOLVED_REJECTED") =>
    runSteppedAdminAction(async (stepUpToken) => {
      await apiRequest(`/admin/disputes/${id}/resolve`, {
        method: "POST",
        stepUpToken,
        body: { resolution, resolution_note: `Admin resolution: ${resolution}` },
      });
      setMsg(`Dispute marked ${resolution}.`);
    }, "Dispute resolution failed.");

  const reverseTransaction = (txId: string) =>
    runSteppedAdminAction(async (stepUpToken) => {
      const reason = reverseReason.trim() || "Admin full transaction reversal";
      const res = await apiRequest<{ refund_reference: string; amount_formatted: string }>(
        `/admin/transactions/${txId}/reverse`,
        {
          method: "POST",
          stepUpToken,
          idempotencyKey: `admin-rev-${txId}-${Date.now()}`,
          body: { reason },
        }
      );
      setMsg(`Transaction reversed atomically via compensating entry ${res.refund_reference} (${res.amount_formatted}).`);
      setReverseTargetId(null);
    }, "Reversal failed.");

  const decideApproval = (approvalId: string, decision: "APPROVE" | "REJECT") =>
    runSteppedAdminAction(async (stepUpToken) => {
      const res = await apiRequest<{ status: string }>(`/admin/approvals/${approvalId}/decide`, {
        method: "POST",
        stepUpToken,
        body: { decision, note: `Checker decision ${decision} via Admin Console` },
      });
      setMsg(`Approval request ${res.status}.`);
    }, "Maker-Checker decision failed.");

  const purgeExpiredIdempotency = () =>
    runSteppedAdminAction(async (stepUpToken) => {
      const res = await apiRequest<{ purged_count: number }>("/admin/maintenance/purge-idempotency", {
        method: "POST",
        stepUpToken,
      });
      setMsg(`Maintenance cleanup removed ${res.purged_count} expired idempotency record(s).`);
    }, "Idempotency cleanup failed.");

  const createFeePolicy = (e: React.FormEvent) => {
    e.preventDefault();
    void runSteppedAdminAction(async (stepUpToken) => {
      const created = await apiRequest<FeePolicyItem>("/admin/fee-policies", {
        method: "POST",
        stepUpToken,
        body: {
          operation_type: feeOp,
          currency: feeCurr,
          flat_fee_minor: Number.parseInt(feeFlatMinor || "0", 10),
          fee_bps: Number.parseInt(feeBps || "0", 10),
          min_fee_minor: 0,
          description: feeDesc,
        },
      });
      setMsg(`Activated Fee Policy v${created.policy_version} for ${created.operation_type}/${created.currency}.`);
    }, "Failed to create fee policy.");
  };

  const rollbackFeePolicy = (p: FeePolicyItem) =>
    runSteppedAdminAction(async (stepUpToken) => {
      await apiRequest("/admin/fee-policies/rollback", {
        method: "POST",
        stepUpToken,
        body: {
          operation_type: p.operation_type,
          currency: p.currency,
          target_version: p.policy_version,
          reason: `Admin rollback to v${p.policy_version}`,
        },
      });
      setMsg(`Rolled back ${p.operation_type}/${p.currency} fee policy to v${p.policy_version}.`);
    }, "Fee policy rollback failed.");

  const submitMakerRequest = (e: React.FormEvent) => {
    e.preventDefault();
    void runSteppedAdminAction(async (stepUpToken) => {
      const parsedPayload = JSON.parse(makerPayloadJson) as Record<string, unknown>;
      const res = await apiRequest<{ id: string; action: string }>("/admin/approvals", {
        method: "POST",
        stepUpToken,
        body: {
          action: makerAction,
          target_type: makerTargetType,
          target_id: makerTargetId.trim(),
          payload: parsedPayload,
          reason: makerReason.trim() || "Submitted from Admin Dual-Control queue",
        },
      });
      setMakerTargetId("");
      setMakerReason("");
      setMsg(`Submitted Maker request ${res.action} (${res.id.slice(0, 8)}) awaiting Checker approval.`);
    }, "Maker submission failed.");
  };

  const openAdminSupportCase = async (caseId: string) => {
    try {
      const d = await apiRequest<SupportCaseItem>(`/admin/support/cases/${caseId}`);
      setActiveCase(d);
    } catch (e2) {
      setErr(e2 instanceof ApiError ? e2.message : "Failed to load support case.");
    }
  };

  const globalIntegrity = overview?.global_ledger_integrity as
    | { total_debits_minor: number; total_credits_minor: number; is_zero_sum_balanced: boolean }
    | undefined;

  return (
    <AppLayout
      title="Admin Operations & Financial Governance"
      subtitle="Role-based inspection, freeze/suspend/limits, risk review, reconciliation recovery, outbox & audit trail"
    >
      {msg && <div className="alert alert-success">{msg}</div>}
      {err && <div className="alert alert-error">{err}</div>}

      <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginBottom: 20 }}>
        {(
          [
            ["overview", "Overview & Integrity"],
            ["users", "Users & Wallets"],
            ["transactions", "Transactions & Failed"],
            ["merchants", "Merchants"],
            ["risk", "Risk Engine"],
            ["disputes", "Disputes & Refunds"],
            ["fees", "Fee Policies"],
            ["support", "Support Desk"],
            ["reconciliation", "Reconciliation & Webhooks"],
            ["approvals", "Maker-Checker Approvals"],
            ["outbox", "Outbox & Kafka"],
            ["workers", "Workers Health"],
            ["audit", "Audit Logs"],
          ] as Array<[AdminTab, string]>
        ).map(([k, label]) => (
          <button key={k} className={`btn ${tab === k ? "btn-primary" : "btn-secondary"}`} onClick={() => setTab(k)}>
            {label}
          </button>
        ))}
        <button className="btn btn-secondary" onClick={loadAll} style={{ marginLeft: "auto" }}>
          <RefreshCw size={14} /> Refresh
        </button>
      </div>

      {tab === "overview" && overview && (
        <>
          <div className="grid-4" style={{ marginBottom: 20 }}>
            <div className="card">
              <div style={{ fontSize: 12, color: "var(--text-muted)" }}>USERS / WALLETS</div>
              <div className="tabular" style={{ fontSize: 28, fontWeight: 800 }}>
                {String(overview.users_count)} / {String(overview.wallets_count)}
              </div>
            </div>
            <div className="card">
              <div style={{ fontSize: 12, color: "var(--text-muted)" }}>TX TOTAL / FAILED / PENDING</div>
              <div className="tabular" style={{ fontSize: 24, fontWeight: 800 }}>
                {String(overview.transactions_total)} /{" "}
                <span style={{ color: "var(--color-danger)" }}>{String(overview.transactions_failed)}</span> /{" "}
                <span style={{ color: "var(--color-warning)" }}>{String(overview.transactions_pending_or_unknown)}</span>
              </div>
            </div>
            <div className="card">
              <div style={{ fontSize: 12, color: "var(--text-muted)" }}>OPEN RECON DISCREPANCIES</div>
              <div className="tabular" style={{ fontSize: 28, fontWeight: 800, color: "var(--color-warning)" }}>
                {String(overview.open_reconciliation_discrepancies)}
              </div>
            </div>
            <div className="card">
              <div style={{ fontSize: 12, color: "var(--text-muted)" }}>OUTBOX PENDING / POISON</div>
              <div className="tabular" style={{ fontSize: 28, fontWeight: 800, color: "var(--text-accent)" }}>
                {String(overview.outbox_pending)} / {String(overview.outbox_poison)}
              </div>
            </div>
          </div>
          {globalIntegrity && (
            <div className="card card-hero" style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 16 }}>
              <div>
                <div style={{ display: "flex", alignItems: "center", gap: 10, marginBottom: 8 }}>
                  {globalIntegrity.is_zero_sum_balanced ? (
                    <CheckCircle2 size={22} color="#6ee7b7" />
                  ) : (
                    <ShieldAlert size={22} color="#fda4af" />
                  )}
                  <h3 style={{ margin: 0 }}>Global Double-Entry Accounting Proof</h3>
                </div>
                <div className="mono" style={{ fontSize: 13.5, color: "#cbd5e1" }}>
                  Total Debits: {globalIntegrity.total_debits_minor} minor · Total Credits: {globalIntegrity.total_credits_minor} minor ·
                  Balanced: <strong>{String(globalIntegrity.is_zero_sum_balanced)}</strong>
                </div>
              </div>
              <div style={{ display: "flex", gap: 10, flexWrap: "wrap" }}>
                <button className="btn btn-secondary" onClick={triggerRecon}>
                  <Play size={14} /> Run Reconciliation
                </button>
                <button className="btn btn-secondary" onClick={purgeExpiredIdempotency}>
                  <Trash2 size={14} /> Purge Expired Idempotency
                </button>
              </div>
            </div>
          )}
        </>
      )}

      {tab === "users" && (
        <div className="card">
          <div style={{ display: "flex", gap: 10, marginBottom: 14 }}>
            <input
              className="input"
              style={{ maxWidth: 320 }}
              placeholder="Search user by name, email, or phone..."
              value={userSearch}
              onChange={(e) => setUserSearch(e.target.value)}
            />
            <button className="btn btn-secondary" onClick={loadAll}>
              Search Users
            </button>
          </div>
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>User & Role</th>
                  <th>Wallets & Balances</th>
                  <th>Wallet Controls</th>
                </tr>
              </thead>
              <tbody>
                {users.map((u) => {
                  const ws = (u.wallets as Array<Record<string, unknown>>) || [];
                  return (
                    <tr key={String(u.id)}>
                      <td>
                        <div style={{ fontWeight: 700 }}>{String(u.full_name)}</div>
                        <div style={{ fontSize: 12, color: "var(--text-muted)", marginBottom: 6 }}>{String(u.email)}</div>
                        <select
                          className="select"
                          style={{ width: 170, padding: "4px 8px", fontSize: 12, marginBottom: 6 }}
                          value={String(u.role)}
                          onChange={(e) => setUserRole(String(u.id), e.target.value)}
                        >
          <option value="CUSTOMER">CUSTOMER</option>
                          <option value="MERCHANT">MERCHANT</option>
                          <option value="SUPPORT_AGENT">SUPPORT_AGENT</option>
                          <option value="RISK_OFFICER">RISK_OFFICER</option>
                          <option value="FINANCE_OPERATOR">FINANCE_OPERATOR</option>
                          <option value="APPROVER">APPROVER</option>
                          <option value="ADMIN">ADMIN</option>
                          <option value="SUPER_ADMIN">SUPER_ADMIN</option>
                        </select>
                        <select
                          className="select"
                          style={{ width: 170, padding: "4px 8px", fontSize: 12 }}
                          value={String(u.kyc_tier || "BASIC")}
                          onChange={(e) => setUserKyc(String(u.id), e.target.value)}
                        >
                          <option value="BASIC">KYC: BASIC</option>
                          <option value="VERIFIED">KYC: VERIFIED</option>
                          <option value="FULL">KYC: FULL</option>
                        </select>
                      </td>
                      <td>
                        {ws.map((w) => (
                          <div key={String(w.id)} style={{ fontSize: 12.5, marginBottom: 6 }}>
                            <span className="mono">{String(w.wallet_reference)}</span> · Avail:{" "}
                            <strong>{String(w.available_formatted)}</strong> · Held: {String(w.held_formatted)}{" "}
                            <StatusBadge status={String(w.status)} />
                          </div>
                        ))}
                      </td>
                      <td>
                        {ws.map((w) => (
                          <div key={String(w.id)} style={{ display: "flex", gap: 6, marginBottom: 6, flexWrap: "wrap" }}>
                            {w.status !== "FROZEN" && (
                              <button
                                className="btn btn-amber"
                                style={{ padding: "4px 10px", fontSize: 11.5 }}
                                onClick={() => setWalletStatus(String(w.id), "FROZEN")}
                              >
                                Freeze
                              </button>
                            )}
                            {w.status !== "SUSPENDED" && (
                              <button
                                className="btn btn-danger"
                                style={{ padding: "4px 10px", fontSize: 11.5 }}
                                onClick={() => setWalletStatus(String(w.id), "SUSPENDED")}
                              >
                                Suspend
                              </button>
                            )}
                            {w.status !== "ACTIVE" && (
                              <button
                                className="btn btn-primary"
                                style={{ padding: "4px 10px", fontSize: 11.5 }}
                                onClick={() => setWalletStatus(String(w.id), "ACTIVE")}
                              >
                                Activate
                              </button>
                            )}
                          </div>
                        ))}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {tab === "transactions" && (
        <div className="card">
          <div style={{ display: "flex", gap: 10, marginBottom: 14, justifyContent: "space-between", flexWrap: "wrap" }}>
            <select
              className="select"
              style={{ maxWidth: 220 }}
              value={txFilterStatus}
              onChange={(e) => setTxFilterStatus(e.target.value)}
            >
              <option value="">All Transaction Statuses</option>
              <option value="SUCCEEDED">SUCCEEDED</option>
              <option value="FAILED">FAILED</option>
              <option value="PENDING">PENDING</option>
              <option value="UNKNOWN">UNKNOWN</option>
              <option value="DISPUTED">DISPUTED</option>
              <option value="PARTIALLY_REFUNDED">PARTIALLY_REFUNDED</option>
              <option value="REFUNDED">REFUNDED</option>
              <option value="REVERSED">REVERSED</option>
            </select>
            <div style={{ display: "flex", gap: 8 }}>
              <button
                className="btn btn-secondary"
                onClick={() => downloadProtectedFile(`/admin/reports/transactions?format=csv${txFilterStatus ? `&status=${txFilterStatus}` : ""}`, "nexapay-admin-transactions.csv")}
              >
                <Download size={14} /> Export CSV
              </button>
              <button
                className="btn btn-secondary"
                onClick={() => downloadProtectedFile(`/admin/reports/transactions?format=json${txFilterStatus ? `&status=${txFilterStatus}` : ""}`, "nexapay-admin-transactions.json")}
              >
                <Download size={14} /> Export JSON
              </button>
            </div>
          </div>
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>Reference</th>
                  <th>Type</th>
                  <th>Status</th>
                  <th>Amount</th>
                  <th>External Ref</th>
                  <th>Time</th>
                  <th>Governance</th>
                </tr>
              </thead>
              <tbody>
                {txs.map((t) => {
                  const txId = String(t.id);
                  const txType = String(t.tx_type);
                  const status = String(t.status);
                  const remaining = Number(t.amount_minor || 0) - Number(t.refunded_amount_minor || 0);
                  const reversible =
                    ["TRANSFER", "MERCHANT_PAYMENT"].includes(txType) &&
                    ["SUCCEEDED", "PARTIALLY_REFUNDED", "DISPUTED"].includes(status) &&
                    remaining > 0;
                  return (
                    <tr key={txId}>
                      <td>
                        <Link to={`/transactions/${txId}`} className="mono" style={{ color: "var(--text-accent)", fontWeight: 600 }}>
                          {String(t.reference)}
                        </Link>
                      </td>
                      <td>{txType}</td>
                      <td>
                        <StatusBadge status={status} />
                      </td>
                      <td className="tabular">{String(t.amount_formatted)}</td>
                      <td className="mono" style={{ fontSize: 11.5 }}>
                        {String(t.external_reference || "-")}
                      </td>
                      <td style={{ fontSize: 12 }}>{new Date(String(t.created_at)).toLocaleString()}</td>
                      <td>
                        {reversible && reverseTargetId === txId ? (
                          <div style={{ display: "flex", gap: 6, alignItems: "center", flexWrap: "wrap" }}>
                            <input
                              className="input"
                              style={{ minWidth: 160, padding: "4px 8px", fontSize: 12 }}
                              value={reverseReason}
                              onChange={(e) => setReverseReason(e.target.value)}
                              placeholder="Reversal reason"
                            />
                            <button
                              className="btn btn-danger"
                              style={{ padding: "4px 10px", fontSize: 11.5 }}
                              onClick={() => reverseTransaction(txId)}
                            >
                              Confirm Reverse
                            </button>
                            <button
                              className="btn btn-secondary"
                              style={{ padding: "4px 8px", fontSize: 11.5 }}
                              onClick={() => setReverseTargetId(null)}
                            >
                              Cancel
                            </button>
                          </div>
                        ) : reversible ? (
                          <button
                            className="btn btn-secondary"
                            style={{ padding: "4px 10px", fontSize: 11.5 }}
                            onClick={() => {
                              setReverseTargetId(txId);
                              setReverseReason("Admin full transaction reversal");
                            }}
                          >
                            <RotateCcw size={12} /> Reverse
                          </button>
                        ) : (
                          <span style={{ color: "var(--text-muted)", fontSize: 12 }}>—</span>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          {txNextCursor && (
            <div style={{ marginTop: 12, display: "flex", justifyContent: "flex-end" }}>
              <button
                className="btn btn-secondary"
                onClick={async () => {
                  const res = await apiRequest<{ items: Array<Record<string, unknown>>; next_cursor?: string | null }>(
                    `/admin/transactions?limit=80&cursor=${encodeURIComponent(txNextCursor)}${txFilterStatus ? `&status=${txFilterStatus}` : ""}`
                  );
                  setTxs((prev) => [...prev, ...res.items]);
                  setTxNextCursor(res.next_cursor ?? null);
                }}
              >
                Load Older Transactions
              </button>
            </div>
          )}
        </div>
      )}

      {tab === "merchants" && (
        <div className="card">
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>Merchant Code</th>
                  <th>Business Name</th>
                  <th>Category</th>
                  <th>Wallet Balance</th>
                  <th>Status</th>
                  <th>Actions</th>
                </tr>
              </thead>
              <tbody>
                {merchants.map((m) => {
                  const w = m.wallet as Record<string, unknown> | null;
                  return (
                    <tr key={String(m.id)}>
                      <td className="mono" style={{ color: "var(--text-accent)", fontWeight: 600 }}>{String(m.merchant_code)}</td>
                      <td style={{ fontWeight: 600 }}>{String(m.business_name)}</td>
                      <td>{String(m.category)}</td>
                      <td className="tabular">{w ? String(w.available_formatted) : "-"}</td>
                      <td><StatusBadge status={String(m.status)} /></td>
                      <td>
                        {m.status === "ACTIVE" ? (
                          <button className="btn btn-danger" style={{ padding: "4px 10px", fontSize: 11.5 }} onClick={() => setMerchantStatus(String(m.id), "SUSPENDED")}>
                            Suspend
                          </button>
                        ) : (
                          <button className="btn btn-primary" style={{ padding: "4px 10px", fontSize: 11.5 }} onClick={() => setMerchantStatus(String(m.id), "ACTIVE")}>
                            Activate
                          </button>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {tab === "risk" && (
        <div className="card">
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>Operation</th>
                  <th>Amount</th>
                  <th>Decision</th>
                  <th>Score</th>
                  <th>Reason Codes</th>
                  <th>Review Status</th>
                </tr>
              </thead>
              <tbody>
                {risks.map((r) => (
                  <tr key={String(r.id)}>
                    <td>{String(r.operation)}</td>
                    <td className="tabular">{String(r.amount_formatted)}</td>
                    <td><StatusBadge status={String(r.decision)} /></td>
                    <td className="tabular">{String(r.risk_score)}</td>
                    <td className="mono" style={{ fontSize: 11.5 }}>{((r.reason_codes as string[]) || []).join(", ")}</td>
                    <td>
                      {r.review_note ? (
                        <span className="badge badge-info">{String(r.review_note)}</span>
                      ) : (
                        <button
                          className="btn btn-secondary"
                          style={{ padding: "4px 10px", fontSize: 11.5 }}
                          onClick={async () => {
                            await apiRequest(`/admin/risk-assessments/${String(r.id)}/review`, {
                              method: "POST",
                              body: { review_note: "Reviewed by Risk Ops" },
                            });
                            loadAll();
                          }}
                        >
                          Mark Reviewed
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {tab === "disputes" && (
        <div style={{ display: "flex", flexDirection: "column", gap: 18 }}>
          <div className="card">
            <h3 style={{ margin: "0 0 12px" }}>Customer Disputes Queue</h3>
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr><th>Ref</th><th>Reason</th><th>Status</th><th>Actions</th></tr>
                </thead>
                <tbody>
                  {disputes.map((d) => (
                    <tr key={String(d.id)}>
                      <td className="mono">{String(d.reference)}</td>
                      <td>{String(d.reason_code)}: {String(d.description)}</td>
                      <td><StatusBadge status={String(d.status)} /></td>
                      <td>
                        {["OPEN", "UNDER_REVIEW"].includes(String(d.status)) && (
                          <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                            {d.status === "OPEN" && (
                              <button className="btn btn-secondary" style={{ padding: "4px 10px", fontSize: 11.5 }} onClick={() => resolveDispute(String(d.id), "UNDER_REVIEW")}>
                                Under Review
                              </button>
                            )}
                            <button className="btn btn-primary" style={{ padding: "4px 10px", fontSize: 11.5 }} onClick={() => resolveDispute(String(d.id), "RESOLVED_REFUNDED")}>
                              Resolve & Refund
                            </button>
                            <button className="btn btn-danger" style={{ padding: "4px 10px", fontSize: 11.5 }} onClick={() => resolveDispute(String(d.id), "RESOLVED_REJECTED")}>
                              Reject
                            </button>
                          </div>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          <div className="card">
            <h3 style={{ margin: "0 0 12px" }}>Platform Refund Ledger</h3>
            <div className="table-wrap">
              <table className="table">
                <thead><tr><th>Refund Ref</th><th>Original Tx</th><th>Amount</th><th>Reason</th><th>Status</th></tr></thead>
                <tbody>
                  {refunds.map((rf) => (
                    <tr key={String(rf.id)}>
                      <td className="mono" style={{ color: "var(--text-accent)", fontWeight: 600 }}>{String(rf.reference)}</td>
                      <td className="mono" style={{ fontSize: 11.5 }}>{String(rf.original_transaction_id).slice(0, 8)}</td>
                      <td className="tabular">{String(rf.amount_formatted)}</td>
                      <td>{String(rf.reason)}</td>
                      <td><StatusBadge status={String(rf.status)} /></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}

      {tab === "fees" && (
        <div className="grid-2" style={{ alignItems: "start" }}>
          <div className="card">
            <h3 style={{ margin: "0 0 12px" }}>Create Fee Policy Version</h3>
            <form onSubmit={createFeePolicy} style={{ display: "flex", flexDirection: "column", gap: 10 }}>
              <div className="grid-2">
                <select className="select" value={feeOp} onChange={(e) => setFeeOp(e.target.value)}>
                  <option value="MERCHANT_PAYMENT">MERCHANT_PAYMENT</option>
                  <option value="WITHDRAWAL">WITHDRAWAL</option>
                  <option value="FX_SELL">FX_SELL</option>
                  <option value="TRANSFER">TRANSFER</option>
                </select>
                <select className="select" value={feeCurr} onChange={(e) => setFeeCurr(e.target.value)}>
                  {["INR", "USD", "EUR", "GBP", "SGD", "AED", "JPY", "BHD"].map((c) => (
                    <option key={c} value={c}>{c}</option>
                  ))}
                </select>
              </div>
              <div className="grid-2">
                <div>
                  <label className="field-label">Flat Fee (minor)</label>
                  <input className="input tabular" type="number" min={0} value={feeFlatMinor} onChange={(e) => setFeeFlatMinor(e.target.value)} />
                </div>
                <div>
                  <label className="field-label">Rate (bps, 100 = 1%)</label>
                  <input className="input tabular" type="number" min={0} max={2500} value={feeBps} onChange={(e) => setFeeBps(e.target.value)} />
                </div>
              </div>
              <input className="input" required value={feeDesc} onChange={(e) => setFeeDesc(e.target.value)} placeholder="Policy rationale" />
              <button className="btn btn-primary" type="submit">Activate New Version</button>
            </form>
          </div>
          <div className="card">
            <h3 style={{ margin: "0 0 12px" }}>Policy Versions &amp; Rollback</h3>
            <div className="table-wrap">
              <table className="table">
                <thead><tr><th>Op / Curr</th><th>Ver</th><th>Flat</th><th>BPS</th><th>Status</th><th>Action</th></tr></thead>
                <tbody>
                  {feePolicies.map((fp) => (
                    <tr key={fp.id}>
                      <td className="mono">{fp.operation_type} · {fp.currency}</td>
                      <td className="tabular">v{fp.policy_version}</td>
                      <td className="tabular">{fp.flat_fee_minor}</td>
                      <td className="tabular">{fp.fee_bps} bps</td>
                      <td><StatusBadge status={fp.is_active ? "ACTIVE" : "INACTIVE"} /></td>
                      <td>
                        {!fp.is_active && (
                          <button className="btn btn-secondary" style={{ padding: "4px 9px", fontSize: 11.5 }} onClick={() => rollbackFeePolicy(fp)}>
                            Rollback
                          </button>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}

      {tab === "support" && (
        <div className="grid-2" style={{ alignItems: "start" }}>
          <div className="card">
            <h3 style={{ margin: "0 0 12px" }}>Customer Support Triage Queue</h3>
            <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
              {supportCases.map((c) => (
                <button
                  key={c.id}
                  type="button"
                  onClick={() => void openAdminSupportCase(c.id)}
                  style={{
                    textAlign: "left",
                    padding: "10px 12px",
                    borderRadius: 10,
                    cursor: "pointer",
                    border: `1px solid ${activeCase?.id === c.id ? "var(--border-accent)" : "var(--border-subtle)"}`,
                    background: "var(--bg-subtle)",
                  }}
                >
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                    <span className="mono" style={{ fontSize: 12, color: "var(--text-accent)", fontWeight: 700 }}>{c.reference}</span>
                    <div style={{ display: "flex", gap: 6 }}>
                      <StatusBadge status={c.priority} />
                      <StatusBadge status={c.status} />
                    </div>
                  </div>
                  <div style={{ fontWeight: 700, fontSize: 13.5, marginTop: 4 }}>{c.subject}</div>
                  <div style={{ fontSize: 11.5, color: "var(--text-muted)" }}>{c.customer_name} ({c.customer_masked_email})</div>
                </button>
              ))}
            </div>
          </div>
          {activeCase && (
            <div className="card">
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, marginBottom: 12, flexWrap: "wrap" }}>
                <div>
                  <span className="mono" style={{ fontSize: 12, color: "var(--text-accent)" }}>{activeCase.reference}</span>
                  <h3 style={{ margin: 0 }}>{activeCase.subject}</h3>
                </div>
                <select
                  className="select"
                  style={{ width: 170 }}
                  value={activeCase.status}
                  onChange={async (e) => {
                    await apiRequest(`/admin/support/cases/${activeCase.id}`, {
                      method: "PATCH",
                      body: { status: e.target.value },
                    });
                    await openAdminSupportCase(activeCase.id);
                    loadAll();
                  }}
                >
                  {["OPEN", "IN_PROGRESS", "WAITING_CUSTOMER", "RESOLVED", "CLOSED"].map((st) => (
                    <option key={st} value={st}>{st}</option>
                  ))}
                </select>
              </div>
              <div style={{ display: "flex", flexDirection: "column", gap: 8, marginBottom: 12 }}>
                {(activeCase.notes || []).map((n) => (
                  <div key={n.id} className="surface-inset" style={{ padding: "10px 12px", borderLeft: n.is_internal ? "3px solid var(--color-warning)" : undefined }}>
                    <div style={{ fontSize: 11.5, color: "var(--text-muted)", marginBottom: 3 }}>
                      <strong>{n.author_name}</strong> ({n.author_role}) {n.is_internal && <span className="badge badge-warning">INTERNAL STAFF NOTE</span>}
                    </div>
                    <div style={{ fontSize: 13 }}>{n.body}</div>
                  </div>
                ))}
              </div>
              <form
                onSubmit={async (e) => {
                  e.preventDefault();
                  await apiRequest(`/admin/support/cases/${activeCase.id}/notes`, {
                    method: "POST",
                    body: { body: supportReply, is_internal: supportInternal },
                  });
                  setSupportReply("");
                  await openAdminSupportCase(activeCase.id);
                }}
                style={{ display: "flex", flexDirection: "column", gap: 8 }}
              >
                <textarea className="input" rows={2} required placeholder="Add staff note or customer reply..." value={supportReply} onChange={(e) => setSupportReply(e.target.value)} />
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                  <label style={{ display: "flex", alignItems: "center", gap: 6, fontSize: 12.5 }}>
                    <input type="checkbox" checked={supportInternal} onChange={(e) => setSupportInternal(e.target.checked)} />
                    Internal Staff Only (hidden from customer)
                  </label>
                  <button className="btn btn-primary" type="submit">Post Note</button>
                </div>
              </form>
            </div>
          )}
        </div>
      )}

      {tab === "reconciliation" && (
        <div style={{ display: "flex", flexDirection: "column", gap: 18 }}>
          {(() => {
            const latestDetails = (reconRuns[0]?.details as Record<string, unknown> | undefined)?.ledger_integrity as
              | {
                  is_healthy: boolean;
                  accounts_checked: number;
                  unbalanced_transaction_count: number;
                  projection_mismatch_count: number;
                  negative_user_balance_count: number;
                  currency_totals?: Record<
                    string,
                    { total_debits_minor: number; total_credits_minor: number; is_balanced: boolean }
                  >;
                }
              | undefined;
            if (!latestDetails) return null;
            return (
              <div className="card">
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 12 }}>
                  <h3 style={{ margin: 0 }}>Latest Ledger & Balance-Projection Audit</h3>
                  <StatusBadge status={latestDetails.is_healthy ? "HEALTHY" : "LEDGER_MISMATCH"} />
                </div>
                <div className="grid-4" style={{ marginBottom: 12 }}>
                  <div>
                    <div style={{ fontSize: 11.5, color: "var(--text-muted)" }}>ACCOUNTS AUDITED</div>
                    <div className="tabular" style={{ fontSize: 20, fontWeight: 700 }}>{latestDetails.accounts_checked}</div>
                  </div>
                  <div>
                    <div style={{ fontSize: 11.5, color: "var(--text-muted)" }}>UNBALANCED TXS</div>
                    <div className="tabular" style={{ fontSize: 20, fontWeight: 700 }}>{latestDetails.unbalanced_transaction_count}</div>
                  </div>
                  <div>
                    <div style={{ fontSize: 11.5, color: "var(--text-muted)" }}>PROJECTION DRIFTS</div>
                    <div className="tabular" style={{ fontSize: 20, fontWeight: 700 }}>{latestDetails.projection_mismatch_count}</div>
                  </div>
                  <div>
                    <div style={{ fontSize: 11.5, color: "var(--text-muted)" }}>NEGATIVE USER WALLETS</div>
                    <div className="tabular" style={{ fontSize: 20, fontWeight: 700 }}>{latestDetails.negative_user_balance_count}</div>
                  </div>
                </div>
                {latestDetails.currency_totals && (
                  <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                    {Object.entries(latestDetails.currency_totals).map(([curr, stats]) => (
                      <span key={curr} className={`badge ${stats.is_balanced ? "badge-success" : "badge-danger"} mono`}>
                        {curr}: Debits {stats.total_debits_minor} = Credits {stats.total_credits_minor}
                      </span>
                    ))}
                  </div>
                )}
              </div>
            );
          })()}
          <div className="card">
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 14 }}>
              <h3 style={{ margin: 0 }}>Provider Reconciliation Runs</h3>
              <button className="btn btn-primary" onClick={triggerRecon}>
                <Play size={14} /> Run Reconciliation Engine
              </button>
            </div>
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr><th>Checked</th><th>Matched</th><th>Status Mismatch</th><th>Amount Mismatch</th><th>Unmatched</th><th>Completed</th></tr>
                </thead>
                <tbody>
                  {reconRuns.map((r) => (
                    <tr key={String(r.id)}>
                      <td className="tabular">{String(r.total_checked)}</td>
                      <td className="tabular" style={{ color: "var(--color-success)", fontWeight: 700 }}>{String(r.matched_count)}</td>
                      <td className="tabular" style={{ color: "var(--color-warning)", fontWeight: 700 }}>{String(r.status_mismatch_count)}</td>
                      <td className="tabular" style={{ color: "var(--color-danger)", fontWeight: 700 }}>{String(r.amount_mismatch_count)}</td>
                      <td className="tabular">{String(r.unmatched_count)}</td>
                      <td style={{ fontSize: 12 }}>{r.completed_at ? new Date(String(r.completed_at)).toLocaleString() : "-"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          <div className="card">
            <h3 style={{ margin: "0 0 12px" }}>Settlement Watermark Checkpoints &amp; Detected Discrepancies</h3>
            {reconCheckpoints.length > 0 && (
              <div style={{ display: "flex", gap: 10, flexWrap: "wrap", marginBottom: 14 }}>
                {reconCheckpoints.map((cp) => (
                  <div key={cp.id} className="surface-inset" style={{ padding: "8px 12px", fontSize: 12 }}>
                    <strong className="mono">{cp.provider_name}</strong> · Watermark: {new Date(cp.last_window_end).toLocaleString()}
                    {cp.last_provider_ref && <span className="mono"> · Last Ref: {cp.last_provider_ref}</span>}
                  </div>
                ))}
              </div>
            )}
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr><th>Provider Ref</th><th>Type</th><th>Severity</th><th>Provider Status</th><th>Internal Status</th><th>Resolution</th><th>Action</th></tr>
                </thead>
                <tbody>
                  {discrepancies.map((d) => (
                    <tr key={String(d.id)}>
                      <td className="mono">{String(d.provider_reference)}</td>
                      <td><StatusBadge status={String(d.discrepancy_type)} /></td>
                      <td><StatusBadge status={String(d.severity || "MEDIUM")} /></td>
                      <td><StatusBadge status={String(d.provider_status || "-")} /></td>
                      <td><StatusBadge status={String(d.internal_status || "-")} /></td>
                      <td><StatusBadge status={String(d.resolution_status)} /></td>
                      <td>
                        {d.resolution_status === "OPEN" && (
                          <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                            <button className="btn btn-primary" style={{ padding: "4px 10px", fontSize: 11.5 }} onClick={() => recoverDiscrepancy(String(d.id), "RECOVER")}>
                              Safe Recover
                            </button>
                            <button className="btn btn-amber" style={{ padding: "4px 10px", fontSize: 11.5 }} onClick={() => recoverDiscrepancy(String(d.id), "ESCALATE")}>
                              Escalate
                            </button>
                            <button
                              className="btn btn-secondary"
                              style={{ padding: "4px 10px", fontSize: 11.5 }}
                              onClick={() =>
                                runSteppedAdminAction(async (stepUpToken) => {
                                  await apiRequest(`/admin/reconciliation/discrepancies/${String(d.id)}/assign`, {
                                    method: "PATCH",
                                    stepUpToken,
                                    body: { severity: "CRITICAL" },
                                  });
                                  setMsg("Escalated discrepancy severity to CRITICAL.");
                                }, "Assignment failed.")
                              }
                            >
                              Flag CRITICAL
                            </button>
                            <button className="btn btn-secondary" style={{ padding: "4px 10px", fontSize: 11.5 }} onClick={() => recoverDiscrepancy(String(d.id), "IGNORE")}>
                              Ignore
                            </button>
                          </div>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          <div className="card">
            <h3 style={{ margin: "0 0 12px" }}>Simulated Provider Ledger & Webhook Events</h3>
            <div className="grid-2">
              <div className="table-wrap">
                <table className="table">
                  <thead><tr><th>Provider Ref</th><th>Op</th><th>Sim Mode</th><th>Status</th></tr></thead>
                  <tbody>
                    {providerRecords.provider_transactions.slice(0, 12).map((p) => (
                      <tr key={String(p.id)}>
                        <td className="mono" style={{ fontSize: 11.5 }}>{String(p.provider_reference)}</td>
                        <td>{String(p.operation_type)}</td>
                        <td>{String(p.sim_mode)}</td>
                        <td><StatusBadge status={String(p.status)} /></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <div className="table-wrap">
                <table className="table">
                  <thead><tr><th>Event ID</th><th>Ref</th><th>Sig OK</th><th>Processing</th></tr></thead>
                  <tbody>
                    {providerRecords.webhook_events.slice(0, 12).map((w) => (
                      <tr key={String(w.id)}>
                        <td className="mono" style={{ fontSize: 11 }}>{String(w.provider_event_id)}</td>
                        <td className="mono" style={{ fontSize: 11 }}>{String(w.provider_reference)}</td>
                        <td>{w.signature_verified ? "YES" : "NO"}</td>
                        <td><StatusBadge status={String(w.processing_status)} /></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          </div>
        </div>
      )}

      {tab === "approvals" && (
        <div style={{ display: "flex", flexDirection: "column", gap: 18 }}>
          <div className="card">
            <h3 style={{ margin: "0 0 12px" }}>Submit Dual-Control Maker Request</h3>
            <form onSubmit={submitMakerRequest} style={{ display: "flex", flexDirection: "column", gap: 10 }}>
              <div className="grid-3">
                <select className="select" value={makerAction} onChange={(e) => setMakerAction(e.target.value)}>
                  <option value="MANUAL_ADJUSTMENT">MANUAL_ADJUSTMENT</option>
                  <option value="HIGH_VALUE_REFUND">HIGH_VALUE_REFUND</option>
                  <option value="WALLET_UNFREEZE">WALLET_UNFREEZE</option>
                  <option value="WALLET_LIMITS_UPDATE">WALLET_LIMITS_UPDATE</option>
                  <option value="TRANSACTION_REVERSE">TRANSACTION_REVERSE</option>
                  <option value="FEE_POLICY_UPDATE">FEE_POLICY_UPDATE</option>
                  <option value="CONFIG_ROLLBACK">CONFIG_ROLLBACK</option>
                  <option value="PROVIDER_SECRET_ROTATE">PROVIDER_SECRET_ROTATE</option>
                  <option value="ROLE_CHANGE">ROLE_CHANGE</option>
                </select>
                <input className="input" value={makerTargetType} onChange={(e) => setMakerTargetType(e.target.value)} placeholder="Target Type (WALLET/TX/POLICY)" />
                <input className="input mono" required value={makerTargetId} onChange={(e) => setMakerTargetId(e.target.value)} placeholder="Target UUID / Identifier" />
              </div>
              <div className="grid-2">
                <input className="input mono" value={makerPayloadJson} onChange={(e) => setMakerPayloadJson(e.target.value)} placeholder="JSON payload" />
                <input className="input" required value={makerReason} onChange={(e) => setMakerReason(e.target.value)} placeholder="Reason for dual-control action" />
              </div>
              <div>
                <button className="btn btn-primary" type="submit">Submit Maker Request</button>
              </div>
            </form>
          </div>

          <div className="card">
            <h3 style={{ margin: "0 0 12px" }}>Dual-Control Maker-Checker Queue</h3>
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>Action</th>
                  <th>Target</th>
                  <th>Reason</th>
                  <th>Status</th>
                  <th>Maker</th>
                  <th>Decision</th>
                </tr>
              </thead>
              <tbody>
                {approvals.map((a) => (
                  <tr key={String(a.id)}>
                    <td className="mono" style={{ fontWeight: 600 }}>{String(a.action)}</td>
                    <td className="mono" style={{ fontSize: 11.5 }}>
                      {String(a.target_type)}:{String(a.target_id).slice(0, 8)}
                    </td>
                    <td>{String(a.reason)}</td>
                    <td><StatusBadge status={String(a.status)} /></td>
                    <td className="mono" style={{ fontSize: 11.5 }}>{String(a.requested_by_user_id).slice(0, 8)}</td>
                    <td>
                      {a.status === "PENDING" ? (
                        <div style={{ display: "flex", gap: 6 }}>
                          <button
                            className="btn btn-primary"
                            style={{ padding: "4px 10px", fontSize: 11.5 }}
                            onClick={() => decideApproval(String(a.id), "APPROVE")}
                          >
                            Approve & Execute
                          </button>
                          <button
                            className="btn btn-danger"
                            style={{ padding: "4px 10px", fontSize: 11.5 }}
                            onClick={() => decideApproval(String(a.id), "REJECT")}
                          >
                            Reject
                          </button>
                        </div>
                      ) : (
                        <span style={{ fontSize: 12, color: "var(--text-muted)" }}>{String(a.decision_note || "-")}</span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          </div>
        </div>
      )}

      {tab === "outbox" && (
        <div className="card">
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 14, flexWrap: "wrap", gap: 10 }}>
            <h3 style={{ margin: 0 }}>Transactional Outbox & Event Bus Health</h3>
            <div style={{ display: "flex", gap: 8 }}>
              <button
                className={`btn ${outageSim ? "btn-danger" : "btn-amber"}`}
                onClick={() =>
                  runSteppedAdminAction(async (stepUpToken) => {
                    await apiRequest("/admin/outbox/simulate-outage", {
                      method: "POST",
                      stepUpToken,
                      body: { simulate_outage: !outageSim },
                    });
                    setMsg("Updated Kafka outage simulation mode.");
                  }, "Failed to toggle outage simulation.")
                }
              >
                {outageSim ? "Stop Kafka Outage Simulation" : "Simulate Kafka Outage"}
              </button>
              <button
                className="btn btn-primary"
                onClick={() =>
                  runSteppedAdminAction(async (stepUpToken) => {
                    await apiRequest("/admin/outbox/flush", { method: "POST", stepUpToken });
                    setMsg("Outbox batch flushed.");
                  }, "Failed to flush outbox.")
                }
              >
                Flush Pending Outbox
              </button>
            </div>
          </div>
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr><th>Event Type</th><th>Topic</th><th>Status</th><th>Retries</th><th>Channel</th><th>Action / Error</th></tr>
              </thead>
              <tbody>
                {outboxEvents.map((e) => (
                  <tr key={String(e.id)}>
                    <td className="mono">{String(e.event_type)}</td>
                    <td className="mono" style={{ fontSize: 11.5 }}>{String(e.topic)}</td>
                    <td><StatusBadge status={String(e.status)} /></td>
                    <td className="tabular">{String(e.retry_count)}</td>
                    <td>{String(e.delivery_channel || "-")}</td>
                    <td>
                      {["POISON", "RETRYING"].includes(String(e.status)) ? (
                        <button
                          className="btn btn-secondary"
                          style={{ padding: "3px 8px", fontSize: 11.5 }}
                          onClick={() =>
                            runSteppedAdminAction(async (stepUpToken) => {
                              await apiRequest(`/admin/outbox/${String(e.id)}/retry`, { method: "POST", stepUpToken });
                              setMsg("Retried outbox event.");
                            }, "Failed to retry outbox event.")
                          }
                        >
                          Retry Now
                        </button>
                      ) : (
                        <span style={{ fontSize: 11.5, color: "var(--color-danger)" }}>{String(e.last_error || "-")}</span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {tab === "workers" && (
        <div className="card">
          <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 12 }}>
            <Activity size={18} color="#6d28d9" />
            <h3 style={{ margin: 0 }}>Background Worker Heartbeats</h3>
          </div>
          {workers.length === 0 ? (
            <div className="surface-inset" style={{ padding: 14, color: "var(--text-muted)", fontSize: 13 }}>
              No standalone worker heartbeats recorded yet (run workers or check `/health/workers`).
            </div>
          ) : (
            <div className="table-wrap">
              <table className="table">
                <thead><tr><th>Worker</th><th>Status</th><th>Stale</th><th>Processed</th><th>Queue Depth</th><th>Last Heartbeat</th><th>Last Error</th></tr></thead>
                <tbody>
                  {workers.map((w) => (
                    <tr key={w.worker_name}>
                      <td className="mono" style={{ fontWeight: 600 }}>{w.worker_name}</td>
                      <td><StatusBadge status={w.status} /></td>
                      <td>{w.is_stale ? <span className="badge badge-danger">STALE</span> : <span className="badge badge-success">LIVE</span>}</td>
                      <td className="tabular">{w.processed_count}</td>
                      <td className="tabular">{w.queue_depth}</td>
                      <td style={{ fontSize: 12 }}>{new Date(w.last_heartbeat_at).toLocaleString()}</td>
                      <td style={{ fontSize: 11.5, color: "var(--color-danger)" }}>{w.last_error || "-"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}

      {tab === "audit" && (
        <div className="card">
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr><th>Action</th><th>Target</th><th>Actor Role</th><th>Reason</th><th>Request ID</th><th>Time</th></tr>
              </thead>
              <tbody>
                {auditLogs.map((a) => (
                  <tr key={String(a.id)}>
                    <td className="mono" style={{ color: "var(--text-accent)", fontWeight: 600 }}>{String(a.action)}</td>
                    <td className="mono" style={{ fontSize: 11.5 }}>
                      {String(a.target_type)}:{String(a.target_id).slice(0, 8)}
                    </td>
                    <td>{String(a.actor_role || "SYSTEM")}</td>
                    <td style={{ fontSize: 12.5 }}>{String(a.reason || "-")}</td>
                    <td className="mono" style={{ fontSize: 11 }}>{String(a.request_id || "-").slice(0, 12)}</td>
                    <td style={{ fontSize: 12 }}>{new Date(String(a.created_at)).toLocaleString()}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {auditNextCursor && (
            <div style={{ marginTop: 12, display: "flex", justifyContent: "flex-end" }}>
              <button
                className="btn btn-secondary"
                onClick={async () => {
                  const res = await apiRequest<{ items: Array<Record<string, unknown>>; next_cursor?: string | null }>(
                    `/admin/audit-logs?limit=60&cursor=${encodeURIComponent(auditNextCursor)}`
                  );
                  setAuditLogs((prev) => [...prev, ...res.items]);
                  setAuditNextCursor(res.next_cursor ?? null);
                }}
              >
                Load Older Audit Events
              </button>
            </div>
          )}
        </div>
      )}
      <StepUpModal
        open={stepUpOpen}
        reasonCodes={stepUpReasons}
        onClose={() => {
          setStepUpOpen(false);
          pendingAdminActionRef.current = null;
        }}
        onVerified={async (token) => {
          setStepUpOpen(false);
          const fn = pendingAdminActionRef.current;
          pendingAdminActionRef.current = null;
          if (fn) {
            await fn(token);
          }
        }}
      />
    </AppLayout>
  );
};
