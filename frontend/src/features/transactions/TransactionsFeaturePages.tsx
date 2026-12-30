import React, { useCallback, useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { CheckCircle2, Download, Printer, RefreshCw } from "lucide-react";
import { AppLayout } from "../../components/Layout";
import { StatusBadge } from "../../components/StatusBadge";
import { useAuth } from "../../context/AuthContext";
import { apiRequest, ApiError, downloadProtectedFile } from "../../services/api";
import type { TransactionDetail, TransactionItem } from "../../types";


export const TransactionsPage: React.FC = () => {
  const { wallets, refreshAll, realtimeVersion } = useAuth();
  const [items, setItems] = useState<TransactionItem[]>([]);
  const [walletFilter, setWalletFilter] = useState("");
  const [q, setQ] = useState("");
  const [txType, setTxType] = useState("");
  const [status, setStatus] = useState("");
  const [cursorHistory, setCursorHistory] = useState<Array<string | null>>([]);
  const [currentCursor, setCurrentCursor] = useState<string | null>(null);
  const [nextCursor, setNextCursor] = useState<string | null>(null);
  const [hasMore, setHasMore] = useState(false);
  const pageSize = 25;

  const load = useCallback((cursor: string | null = null) => {
    const params = new URLSearchParams({ limit: String(pageSize) });
    if (cursor) params.set("cursor", cursor);
    if (walletFilter) params.set("wallet_id", walletFilter);
    if (q.trim()) params.set("q", q.trim());
    if (txType) params.set("tx_type", txType);
    if (status) params.set("status", status);
    apiRequest<{ items: TransactionItem[]; next_cursor?: string | null; has_more?: boolean }>(
      `/transactions?${params.toString()}`
    )
      .then((r) => {
        setItems(r.items);
        setCurrentCursor(cursor);
        setNextCursor(r.next_cursor ?? null);
        setHasMore(Boolean(r.has_more));
      })
      .catch(() => {});
  }, [walletFilter, q, txType, status]);

  useEffect(() => {
    setCursorHistory([]);
    load(null);
  }, [walletFilter, txType, status, load]);

  useEffect(() => {
    if (realtimeVersion > 0) {
      load(currentCursor);
    }
  }, [realtimeVersion, load, currentCursor]);

  const exportWalletId = walletFilter || wallets[0]?.id || "";

  return (
    <AppLayout title="Transaction History & Statements" subtitle="Searchable payment history with per-wallet CSV, JSON, and PDF statements">
      <div className="card" style={{ marginBottom: 18 }}>
        <div style={{ display: "flex", gap: 10, flexWrap: "wrap", alignItems: "center", justifyContent: "space-between" }}>
          <div style={{ display: "flex", gap: 10, flexWrap: "wrap", flex: 1 }}>
            <input className="input" style={{ maxWidth: 220 }} placeholder="Search reference or description..." value={q} onChange={(e) => setQ(e.target.value)} />
            <select className="select" style={{ maxWidth: 190 }} value={walletFilter} onChange={(e) => setWalletFilter(e.target.value)}>
              <option value="">All Wallets</option>
              {wallets.map((w) => (
                <option key={w.id} value={w.id}>
                  {w.currency} · {w.label}
                </option>
              ))}
            </select>
            <select className="select" style={{ maxWidth: 170 }} value={txType} onChange={(e) => setTxType(e.target.value)}>
              <option value="">All Types</option>
              <option value="FUNDING">FUNDING</option>
              <option value="TRANSFER">TRANSFER</option>
              <option value="WITHDRAWAL">WITHDRAWAL</option>
              <option value="MERCHANT_PAYMENT">MERCHANT_PAYMENT</option>
              <option value="FX_SELL">FX_SELL</option>
              <option value="FX_BUY">FX_BUY</option>
              <option value="REFUND">REFUND</option>
              <option value="MERCHANT_SETTLEMENT">MERCHANT_SETTLEMENT</option>
            </select>
            <select className="select" style={{ maxWidth: 165 }} value={status} onChange={(e) => setStatus(e.target.value)}>
              <option value="">All Statuses</option>
              <option value="SUCCEEDED">SUCCEEDED</option>
              <option value="PENDING">PENDING</option>
              <option value="UNKNOWN">UNKNOWN</option>
              <option value="FAILED">FAILED</option>
              <option value="PARTIALLY_REFUNDED">PARTIALLY_REFUNDED</option>
              <option value="REFUNDED">REFUNDED</option>
              <option value="REVERSED">REVERSED</option>
              <option value="DISPUTED">DISPUTED</option>
            </select>
            <button
              className="btn btn-secondary"
              onClick={() => {
                setCursorHistory([]);
                load(null);
              }}
            >
              Filter
            </button>
          </div>
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
            <button
              className="btn btn-secondary"
              onClick={() => downloadProtectedFile(`/statements?format=json${exportWalletId ? `&wallet_id=${exportWalletId}` : ""}`, "nexapay-statement.json")}
            >
              <Download size={14} /> JSON
            </button>
            <button
              className="btn btn-secondary"
              onClick={() => downloadProtectedFile(`/statements?format=csv${exportWalletId ? `&wallet_id=${exportWalletId}` : ""}`, "nexapay-statement.csv")}
            >
              <Download size={14} /> CSV Statement
            </button>
            <button
              className="btn btn-primary"
              onClick={() => downloadProtectedFile(`/statements?format=pdf${exportWalletId ? `&wallet_id=${exportWalletId}` : ""}`, "nexapay-statement.pdf")}
            >
              <Download size={14} /> PDF Statement
            </button>
          </div>
        </div>
      </div>

      <div className="card">
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th>Reference</th>
                <th>Type</th>
                <th>Category</th>
                <th>Description</th>
                <th>Status</th>
                <th style={{ textAlign: "right" }}>Amount</th>
                <th>Timestamp</th>
              </tr>
            </thead>
            <tbody>
              {items.map((tx) => (
                <tr key={tx.id}>
                  <td>
                    <Link to={`/transactions/${tx.id}`} className="mono" style={{ color: "var(--text-accent)", fontWeight: 600 }}>
                      {tx.reference}
                    </Link>
                  </td>
                  <td>{tx.tx_type}</td>
                  <td><span className="badge badge-neutral">{tx.category}</span></td>
                  <td style={{ color: "var(--text-secondary)" }}>{tx.description || "-"}</td>
                  <td>
                    <div style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
                      <StatusBadge status={tx.status} />
                      {["PENDING", "PROCESSING", "UNKNOWN"].includes(tx.status) && (
                        <button
                          type="button"
                          className="btn btn-secondary"
                          style={{ padding: "2px 7px", fontSize: 11 }}
                          title="Sync provider settlement status"
                          onClick={async () => {
                            await apiRequest(`/transactions/${tx.id}/sync-status`, { method: "POST" });
                            load(currentCursor);
                            await refreshAll();
                          }}
                        >
                          <RefreshCw size={11} /> Sync
                        </button>
                      )}
                    </div>
                  </td>
                  <td className="tabular" style={{ textAlign: "right", fontWeight: 700, color: tx.direction === "INCOMING" ? "var(--color-success)" : undefined }}>
                    {tx.direction === "INCOMING" ? "+" : tx.direction === "OUTGOING" ? "-" : ""}
                    {tx.amount_formatted}
                  </td>
                  <td style={{ fontSize: 12, color: "var(--text-muted)" }}>{new Date(tx.created_at).toLocaleString()}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginTop: 14 }}>
          <span style={{ fontSize: 12.5, color: "var(--text-muted)" }}>
            Page {cursorHistory.length + 1} · Showing {items.length} row(s)
          </span>
          <div style={{ display: "flex", gap: 8 }}>
            <button
              className="btn btn-secondary"
              disabled={cursorHistory.length === 0}
              onClick={() => {
                const prevCursor = cursorHistory[cursorHistory.length - 1] ?? null;
                setCursorHistory((prev) => prev.slice(0, -1));
                load(prevCursor);
              }}
            >
              Previous
            </button>
            <button
              className="btn btn-secondary"
              disabled={!hasMore || !nextCursor}
              onClick={() => {
                if (!nextCursor) return;
                setCursorHistory((prev) => [...prev, currentCursor]);
                load(nextCursor);
              }}
            >
              Next
            </button>
          </div>
        </div>
      </div>
    </AppLayout>
  );
};

export const TransactionDetailPage: React.FC = () => {
  const { id } = useParams<{ id: string }>();
  const { refreshAll, realtimeVersion } = useAuth();
  const [detail, setDetail] = useState<TransactionDetail | null>(null);
  const [disputeReason, setDisputeReason] = useState("UNAUTHORIZED_OR_ERROR");
  const [disputeDesc, setDisputeDesc] = useState("");
  const [disputeEvidenceTitle, setDisputeEvidenceTitle] = useState("");
  const [disputeEvidenceUrl, setDisputeEvidenceUrl] = useState("");
  const [syncing, setSyncing] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);

  const load = () => {
    if (!id) return;
    apiRequest<TransactionDetail>(`/transactions/${id}`)
      .then(setDetail)
      .catch((e) => setErr(e instanceof ApiError ? e.message : "Failed to load transaction."));
  };
  useEffect(load, [id, realtimeVersion]);

  const syncNow = async () => {
    if (!id) return;
    setSyncing(true);
    setErr(null);
    try {
      const refreshed = await apiRequest<TransactionDetail>(`/transactions/${id}/sync-status`, { method: "POST" });
      setDetail(refreshed);
      await refreshAll();
    } catch (e2) {
      setErr(e2 instanceof ApiError ? e2.message : "Sync failed.");
    } finally {
      setSyncing(false);
    }
  };

  const raiseDispute = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!detail) return;
    try {
      const evidence = disputeEvidenceTitle.trim()
        ? [
            {
              title: disputeEvidenceTitle.trim(),
              attachment_url: disputeEvidenceUrl.trim() || null,
            },
          ]
        : [];
      await apiRequest("/disputes", {
        method: "POST",
        body: {
          transaction_id: detail.id,
          reason_code: disputeReason,
          description: disputeDesc,
          evidence,
        },
      });
      setMsg("Dispute raised and flagged for finance operations.");
      setDisputeDesc("");
      setDisputeEvidenceTitle("");
      setDisputeEvidenceUrl("");
      load();
    } catch (e2) {
      setErr(e2 instanceof ApiError ? e2.message : "Failed to raise dispute.");
    }
  };

  return (
    <AppLayout title="Receipt & Ledger Breakdown" subtitle="Verified double-entry balance trail, status timeline, and official PDF receipt">
      {err && <div className="alert alert-error">{err}</div>}
      {msg && <div className="alert alert-success">{msg}</div>}
      {!detail ? (
        <div className="card">Loading transaction trace...</div>
      ) : (
        <>
          <div className="card card-hero" style={{ marginBottom: 20 }}>
            <div style={{ display: "flex", justifyContent: "space-between", flexWrap: "wrap", gap: 12 }}>
              <div>
                <div className="mono" style={{ fontSize: 13, color: "#c4b5fd" }}>{detail.reference}</div>
                <h2 className="tabular" style={{ margin: "6px 0", fontSize: 32, color: "#ffffff" }}>{detail.amount_formatted}</h2>
                <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
                  <StatusBadge status={detail.status} />
                  <span className="badge badge-neutral">{detail.tx_type}</span>
                  {detail.ledger_balance_proof.is_balanced && (
                    <span className="badge badge-success">
                      <CheckCircle2 size={12} /> Double-Entry Balanced (∑Debit = ∑Credit)
                    </span>
                  )}
                </div>
              </div>
              <div className="no-print" style={{ display: "flex", gap: 8, alignItems: "flex-start", flexWrap: "wrap" }}>
                {["PENDING", "PROCESSING", "UNKNOWN"].includes(detail.status) && (
                  <button type="button" className="btn btn-amber" disabled={syncing} onClick={syncNow}>
                    <RefreshCw size={14} /> {syncing ? "Syncing..." : "Check Status"}
                  </button>
                )}
                <button type="button" className="btn btn-secondary" onClick={() => window.print()}>
                  <Printer size={15} /> Print
                </button>
                <button
                  className="btn btn-secondary"
                  onClick={() => downloadProtectedFile(`/transactions/${detail.id}/receipt?format=json`, `receipt-${detail.reference}.json`)}
                >
                  <Download size={15} /> JSON Receipt
                </button>
                <button
                  className="btn btn-primary"
                  onClick={() => downloadProtectedFile(`/transactions/${detail.id}/receipt?format=pdf`, `receipt-${detail.reference}.pdf`)}
                >
                  <Download size={15} /> Download PDF Receipt
                </button>
              </div>
            </div>
            <div className="grid-4" style={{ marginTop: 16, paddingTop: 14, borderTop: "1px solid rgba(255,255,255,0.12)", fontSize: 12.5 }}>
              <div>
                <span style={{ color: "#94a3b8" }}>CATEGORY / FEE</span>
                <div style={{ fontWeight: 600 }}>{detail.category} · Fee {detail.fee_formatted || detail.fee_minor}</div>
              </div>
              <div>
                <span style={{ color: "#94a3b8" }}>EXTERNAL PROVIDER REF</span>
                <div className="mono">{detail.external_reference || "Internal Ledger"}</div>
              </div>
              <div>
                <span style={{ color: "#94a3b8" }}>COUNTERPARTY / METHOD</span>
                <div>{String(detail.metadata?.recipient_name || detail.metadata?.merchant_name || detail.metadata?.bank_label || detail.metadata?.method_label || detail.description || "-")}</div>
              </div>
              <div>
                <span style={{ color: "#94a3b8" }}>REFUNDED / LINKED REF</span>
                <div className="tabular">
                  {detail.refunded_amount_formatted || `${detail.refunded_amount_minor} minor`} ({detail.refunds.length} refunds / {detail.disputes.length} disputes)
                  {detail.related_transaction_id && detail.related_transaction_reference && (
                    <div>
                      <Link to={`/transactions/${detail.related_transaction_id}`} className="mono" style={{ color: "#c4b5fd", textDecoration: "underline" }}>
                        Linked: {detail.related_transaction_reference}
                      </Link>
                    </div>
                  )}
                </div>
              </div>
            </div>
          </div>

          {detail.posting_batches && detail.posting_batches.length > 0 && (
            <div className="card" style={{ marginBottom: 20 }}>
              <h3 style={{ margin: "0 0 12px" }}>Verified Double-Entry Posting Batches</h3>
              <div style={{ display: "flex", gap: 10, flexWrap: "wrap" }}>
                {detail.posting_batches.map((b) => (
                  <div key={b.id} className="surface-inset" style={{ padding: "10px 14px", flex: "1 1 220px" }}>
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 4 }}>
                      <span className="badge badge-info">Phase {b.batch_sequence}: {b.posting_phase}</span>
                      <StatusBadge status={b.status} />
                    </div>
                    <div className="mono" style={{ fontSize: 11.5, color: "var(--text-muted)" }}>{b.operation_reference}</div>
                  </div>
                ))}
              </div>
            </div>
          )}

          <div className="card" style={{ marginBottom: 20 }}>
            <h3 style={{ margin: "0 0 12px" }}>Immutable Ledger Entries</h3>
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr>
                    <th>Side</th>
                    <th>Account Code</th>
                    <th>Account Type</th>
                    <th style={{ textAlign: "right" }}>Amount</th>
                    <th style={{ textAlign: "right" }}>Balance After</th>
                  </tr>
                </thead>
                <tbody>
                  {detail.ledger_entries.map((leg) => (
                    <tr key={leg.id}>
                      <td><span className={`badge ${leg.entry_type === "CREDIT" ? "badge-success" : "badge-danger"}`}>{leg.entry_type}</span></td>
                      <td className="mono" style={{ fontSize: 12 }}>{leg.account_code}</td>
                      <td>{leg.account_type}</td>
                      <td className="tabular" style={{ textAlign: "right", fontWeight: 700 }}>{leg.amount_formatted}</td>
                      <td className="tabular" style={{ textAlign: "right" }}>{leg.balance_after_formatted}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          <div className="grid-2">
            <div className="card">
              <h3 style={{ margin: "0 0 12px" }}>State Transition History</h3>
              <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
                {detail.state_history.map((h) => (
                  <div key={h.id} className="surface-inset" style={{ padding: 10 }}>
                    <div style={{ display: "flex", justifyContent: "space-between", marginBottom: 4 }}>
                      <span className="mono" style={{ fontSize: 12 }}>{h.from_status || "NEW"} → {h.to_status}</span>
                      <span style={{ fontSize: 11.5, color: "var(--text-muted)" }}>{new Date(h.created_at).toLocaleString()}</span>
                    </div>
                    <div style={{ fontSize: 12.5, color: "var(--text-secondary)" }}>{h.reason}</div>
                  </div>
                ))}
              </div>
            </div>

            <div className="card">
              <h3 style={{ margin: "0 0 12px" }}>Raise a Transaction Dispute</h3>
              <form onSubmit={raiseDispute} style={{ display: "flex", flexDirection: "column", gap: 10 }}>
                <select className="select" value={disputeReason} onChange={(e) => setDisputeReason(e.target.value)}>
                  <option value="UNAUTHORIZED_OR_ERROR">Unauthorized or Incorrect Amount</option>
                  <option value="DUPLICATE_CHARGE">Duplicate Charge</option>
                  <option value="GOODS_NOT_RECEIVED">Merchant Goods/Service Not Delivered</option>
                </select>
                <textarea className="textarea" rows={3} required minLength={5} placeholder="Describe the issue..." value={disputeDesc} onChange={(e) => setDisputeDesc(e.target.value)} />
                <div className="grid-2">
                  <input
                    className="input"
                    placeholder="Optional evidence title (e.g. Receipt)"
                    value={disputeEvidenceTitle}
                    onChange={(e) => setDisputeEvidenceTitle(e.target.value)}
                  />
                  <input
                    className="input"
                    placeholder="https://... or /receipt/..."
                    value={disputeEvidenceUrl}
                    onChange={(e) => setDisputeEvidenceUrl(e.target.value)}
                  />
                </div>
                <button className="btn btn-amber" type="submit">Submit Dispute</button>
              </form>
            </div>
          </div>
        </>
      )}
    </AppLayout>
  );
};

