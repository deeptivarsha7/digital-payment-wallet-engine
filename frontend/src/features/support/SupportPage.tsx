import React, { useCallback, useEffect, useState } from "react";
import { LifeBuoy, MessageSquarePlus, Send } from "lucide-react";
import { AppLayout } from "../../components/Layout";
import { StatusBadge } from "../../components/StatusBadge";
import { useAuth } from "../../context/AuthContext";
import { apiRequest, ApiError } from "../../services/api";
import type { SupportCaseItem } from "../../types";

export const SupportPage: React.FC = () => {
  const { realtimeVersion } = useAuth();
  const [cases, setCases] = useState<SupportCaseItem[]>([]);
  const [selected, setSelected] = useState<SupportCaseItem | null>(null);
  const [statusFilter, setStatusFilter] = useState("");
  const [subject, setSubject] = useState("");
  const [category, setCategory] = useState("TRANSFER_ISSUE");
  const [priority, setPriority] = useState<"LOW" | "NORMAL" | "HIGH" | "URGENT">("NORMAL");
  const [txId, setTxId] = useState("");
  const [description, setDescription] = useState("");
  const [replyBody, setReplyBody] = useState("");
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const loadCases = useCallback(async () => {
    try {
      const qs = statusFilter ? `?status=${encodeURIComponent(statusFilter)}` : "";
      const res = await apiRequest<{ items: SupportCaseItem[] }>(`/support/cases${qs}`);
      setCases(res.items);
    } catch (e2) {
      setErr(e2 instanceof ApiError ? e2.message : "Failed to load support cases.");
    }
  }, [statusFilter]);

  useEffect(() => {
    void loadCases();
  }, [loadCases, realtimeVersion]);

  const openCase = async (caseId: string) => {
    setErr(null);
    try {
      const detail = await apiRequest<SupportCaseItem>(`/support/cases/${caseId}`);
      setSelected(detail);
    } catch (e2) {
      setErr(e2 instanceof ApiError ? e2.message : "Could not load case thread.");
    }
  };

  const createCase = async (e: React.FormEvent) => {
    e.preventDefault();
    setErr(null);
    setMsg(null);
    setLoading(true);
    try {
      const created = await apiRequest<SupportCaseItem>("/support/cases", {
        method: "POST",
        body: {
          subject,
          category,
          priority,
          transaction_id: txId.trim() || undefined,
          description,
        },
      });
      setSubject("");
      setTxId("");
      setDescription("");
      setMsg(`Support case ${created.reference} opened.`);
      setSelected(created);
      await loadCases();
    } catch (e2) {
      setErr(e2 instanceof ApiError ? e2.message : "Failed to submit support case.");
    } finally {
      setLoading(false);
    }
  };

  const postReply = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selected || !replyBody.trim()) return;
    setErr(null);
    try {
      await apiRequest(`/support/cases/${selected.id}/notes`, {
        method: "POST",
        body: { body: replyBody },
      });
      setReplyBody("");
      await openCase(selected.id);
      await loadCases();
    } catch (e2) {
      setErr(e2 instanceof ApiError ? e2.message : "Failed to post reply.");
    }
  };

  return (
    <AppLayout title="Help & Support Desk" subtitle="Open assistance tickets, link transactions, and track support resolutions">
      {msg && <div className="alert alert-success">{msg}</div>}
      {err && <div className="alert alert-error">{err}</div>}

      <div className="grid-2" style={{ alignItems: "start", marginBottom: 22 }}>
        <div className="card">
          <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 14 }}>
            <MessageSquarePlus size={18} color="#6d28d9" />
            <h3 style={{ margin: 0 }}>Open a Support Ticket</h3>
          </div>
          <form onSubmit={createCase} style={{ display: "flex", flexDirection: "column", gap: 12 }}>
            <div>
              <label className="field-label">Subject</label>
              <input
                className="input"
                required
                minLength={4}
                placeholder="e.g. Delayed bank withdrawal confirmation"
                value={subject}
                onChange={(e) => setSubject(e.target.value)}
              />
            </div>
            <div className="grid-2">
              <div>
                <label className="field-label">Category</label>
                <select className="select" value={category} onChange={(e) => setCategory(e.target.value)}>
                  <option value="TRANSFER_ISSUE">Transfer Issue</option>
                  <option value="FUNDING_PAYOUT">Funding / Bank Payout</option>
                  <option value="MERCHANT_CHECKOUT">Merchant Checkout</option>
                  <option value="ACCOUNT_KYC">Account &amp; KYC</option>
                  <option value="SECURITY">Security Alert</option>
                  <option value="GENERAL">General Inquiry</option>
                </select>
              </div>
              <div>
                <label className="field-label">Priority</label>
                <select className="select" value={priority} onChange={(e) => setPriority(e.target.value as typeof priority)}>
                  <option value="LOW">LOW</option>
                  <option value="NORMAL">NORMAL</option>
                  <option value="HIGH">HIGH</option>
                  <option value="URGENT">URGENT</option>
                </select>
              </div>
            </div>
            <div>
              <label className="field-label">Related Transaction UUID (Optional)</label>
              <input
                className="input mono"
                placeholder="Optional transaction UUID"
                value={txId}
                onChange={(e) => setTxId(e.target.value)}
              />
            </div>
            <div>
              <label className="field-label">Details</label>
              <textarea
                className="input"
                rows={3}
                required
                minLength={5}
                placeholder="Describe what happened cleanly..."
                value={description}
                onChange={(e) => setDescription(e.target.value)}
              />
            </div>
            <button className="btn btn-primary" type="submit" disabled={loading}>
              <LifeBuoy size={15} /> {loading ? "Submitting..." : "Submit Support Case"}
            </button>
          </form>
        </div>

        <div className="card">
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 12 }}>
            <h3 style={{ margin: 0 }}>My Support Cases</h3>
            <select className="select" style={{ width: 165 }} value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)}>
              <option value="">All Statuses</option>
              <option value="OPEN">OPEN</option>
              <option value="IN_PROGRESS">IN_PROGRESS</option>
              <option value="WAITING_CUSTOMER">WAITING_CUSTOMER</option>
              <option value="RESOLVED">RESOLVED</option>
              <option value="CLOSED">CLOSED</option>
            </select>
          </div>
          {cases.length === 0 ? (
            <div className="surface-inset" style={{ padding: 16, fontSize: 13, color: "var(--text-muted)" }}>
              No support tickets yet. Use the form to reach operations support.
            </div>
          ) : (
            <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
              {cases.map((c) => (
                <button
                  key={c.id}
                  type="button"
                  onClick={() => void openCase(c.id)}
                  style={{
                    textAlign: "left",
                    padding: "11px 13px",
                    borderRadius: 10,
                    cursor: "pointer",
                    border: `1px solid ${selected?.id === c.id ? "var(--border-accent)" : "var(--border-subtle)"}`,
                    background: selected?.id === c.id ? "rgba(37,99,235,0.06)" : "var(--bg-subtle)",
                  }}
                >
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
                    <span className="mono" style={{ fontSize: 12, color: "var(--text-accent)", fontWeight: 700 }}>{c.reference}</span>
                    <div style={{ display: "flex", gap: 6 }}>
                      <StatusBadge status={c.priority} />
                      <StatusBadge status={c.status} />
                    </div>
                  </div>
                  <div style={{ fontWeight: 700, fontSize: 13.5, marginTop: 4 }}>{c.subject}</div>
                  <div style={{ fontSize: 11.5, color: "var(--text-muted)", marginTop: 3 }}>
                    {c.category} · Updated {new Date(c.updated_at).toLocaleString()}
                  </div>
                </button>
              ))}
            </div>
          )}
        </div>
      </div>

      {selected && (
        <div className="card">
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 10, marginBottom: 14 }}>
            <div>
              <span className="mono" style={{ fontSize: 12, color: "var(--text-accent)", fontWeight: 700 }}>{selected.reference}</span>
              <h3 style={{ margin: "2px 0 0" }}>{selected.subject}</h3>
            </div>
            <div style={{ display: "flex", gap: 8 }}>
              <StatusBadge status={selected.priority} />
              <StatusBadge status={selected.status} />
            </div>
          </div>

          <div style={{ display: "flex", flexDirection: "column", gap: 10, marginBottom: 16 }}>
            {(selected.notes || []).map((n) => (
              <div key={n.id} className="surface-inset" style={{ padding: "11px 14px" }}>
                <div style={{ display: "flex", justifyContent: "space-between", fontSize: 12, color: "var(--text-muted)", marginBottom: 4 }}>
                  <strong>{n.author_name} ({n.author_role})</strong>
                  <span>{new Date(n.created_at).toLocaleString()}</span>
                </div>
                <div style={{ fontSize: 13.5, lineHeight: 1.5 }}>{n.body}</div>
              </div>
            ))}
          </div>

          {selected.status !== "CLOSED" && (
            <form onSubmit={postReply} style={{ display: "flex", gap: 8 }}>
              <input
                className="input"
                required
                minLength={2}
                placeholder="Add a public follow-up note for support..."
                value={replyBody}
                onChange={(e) => setReplyBody(e.target.value)}
              />
              <button className="btn btn-primary" type="submit">
                <Send size={14} /> Reply
              </button>
            </form>
          )}
        </div>
      )}
    </AppLayout>
  );
};
