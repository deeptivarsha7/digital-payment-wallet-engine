import React, { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { CheckCircle2, Download, KeyRound, Printer, RefreshCw, ShieldCheck } from "lucide-react";
import { AppLayout } from "../../components/Layout";
import { QrCodeBox } from "../../components/QrCodeBox";
import { parseMajorToMinorStrict, StatusBadge } from "../../components/StatusBadge";
import { useAuth } from "../../context/AuthContext";
import { apiRequest, ApiError, downloadProtectedFile } from "../../services/api";
import { stepForCurrency } from "../../utils/currency";
import { loadOrCreateIdempotencyKey, rotateIdempotencyKey } from "../../utils/idempotency";
import type { ActiveSessionItem, TransactionDetail, TransactionItem } from "../../types";


export const RefundsPage: React.FC = () => {
  const { refreshAll, realtimeVersion } = useAuth();
  const [items, setItems] = useState<Array<Record<string, unknown>>>([]);
  const [recentTxs, setRecentTxs] = useState<TransactionItem[]>([]);
  const [txId, setTxId] = useState("");
  const [amount, setAmount] = useState("200");
  const [reason, setReason] = useState("Customer return");
  const [submitting, setSubmitting] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);

  const load = () => {
    apiRequest<{ items: Array<Record<string, unknown>> }>("/refunds")
      .then((r) => setItems(r.items))
      .catch(() => {});
    apiRequest<{ items: TransactionItem[] }>("/transactions?limit=30")
      .then((r) =>
        setRecentTxs(
          r.items.filter(
            (t) =>
              ["MERCHANT_PAYMENT", "TRANSFER"].includes(t.tx_type) &&
              ["SUCCEEDED", "PARTIALLY_REFUNDED"].includes(t.status)
          )
        )
      )
      .catch(() => {});
  };
  useEffect(load, [realtimeVersion]);

  const matchedTx = recentTxs.find((t) => t.id === txId.trim());
  const refundCurrency = matchedTx?.currency || "INR";

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (submitting) return;
    setErr(null);
    setMsg(null);
    setSubmitting(true);
    try {
      const minor = parseMajorToMinorStrict(amount, refundCurrency);
      const refundKey = loadOrCreateIdempotencyKey("refund-create");
      const res = await apiRequest<Record<string, unknown>>("/refunds", {
        method: "POST",
        idempotencyKey: refundKey,
        body: { original_transaction_id: txId.trim(), amount_minor: minor, reason },
      });
      rotateIdempotencyKey("refund-create");
      setMsg(`Refund ${String(res.refund_reference)} processed (${String(res.amount_formatted)}).`);
      load();
      await refreshAll();
    } catch (e2) {
      setErr(e2 instanceof ApiError || e2 instanceof Error ? e2.message : "Refund failed.");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <AppLayout title="Refunds & Compensating Reversals" subtitle="Full and multiple partial refunds backed by immutable compensating entries">
      {msg && <div className="alert alert-success">{msg}</div>}
      {err && <div className="alert alert-error">{err}</div>}
      <div className="grid-2" style={{ alignItems: "start" }}>
        <div className="card">
          <h3 style={{ margin: "0 0 12px" }}>Issue Partial or Full Refund</h3>
          <form onSubmit={submit} style={{ display: "flex", flexDirection: "column", gap: 12 }}>
            {recentTxs.length > 0 && (
              <div>
                <label className="field-label">Select Eligible Transaction</label>
                <select className="select" value={matchedTx ? matchedTx.id : ""} onChange={(e) => setTxId(e.target.value)}>
                  <option value="">-- Choose a recent payment or paste UUID below --</option>
                  {recentTxs.map((t) => (
                    <option key={t.id} value={t.id}>
                      {t.reference} · {t.amount_formatted} · {t.description || t.tx_type}
                    </option>
                  ))}
                </select>
              </div>
            )}
            <div>
              <label className="field-label">Original Transaction UUID</label>
              <input className="input mono" required placeholder="Paste transaction_id UUID" value={txId} onChange={(e) => setTxId(e.target.value)} />
            </div>
            <div>
              <label className="field-label">Refund Amount ({refundCurrency})</label>
              <input
                className="input tabular"
                type="number"
                step={stepForCurrency(refundCurrency)}
                min={stepForCurrency(refundCurrency)}
                required
                value={amount}
                onChange={(e) => setAmount(e.target.value)}
              />
            </div>
            <div>
              <label className="field-label">Reason</label>
              <input className="input" required value={reason} onChange={(e) => setReason(e.target.value)} />
            </div>
            <button className="btn btn-primary" type="submit" disabled={submitting}>
              {submitting ? "Processing Refund..." : "Execute Refund"}
            </button>
          </form>
        </div>
        <div className="card">
          <h3 style={{ margin: "0 0 12px" }}>Refund History</h3>
          {items.length === 0 ? (
            <div className="surface-inset" style={{ padding: 14, color: "var(--text-muted)", fontSize: 13 }}>No refunds issued yet.</div>
          ) : (
            items.map((r) => (
              <div key={String(r.id)} style={{ padding: 10, borderBottom: "1px solid var(--border-subtle)" }}>
                <div style={{ display: "flex", justifyContent: "space-between" }}>
                  <span className="mono" style={{ color: "var(--text-accent)", fontWeight: 600 }}>{String(r.reference)}</span>
                  <StatusBadge status={String(r.status)} />
                </div>
                <div className="tabular" style={{ fontWeight: 700 }}>{String(r.amount_formatted)}</div>
                <div style={{ fontSize: 12, color: "var(--text-secondary)" }}>{String(r.reason)}</div>
              </div>
            ))
          )}
        </div>
      </div>
    </AppLayout>
  );
};

export const RecurringPage: React.FC = () => {
  const { wallets, refreshAll, realtimeVersion } = useAuth();
  const [items, setItems] = useState<Array<Record<string, unknown>>>([]);
  const [walletId, setWalletId] = useState("");
  const [recipientEmail, setRecipientEmail] = useState("");
  const [amount, setAmount] = useState("250");
  const [frequency, setFrequency] = useState("MONTHLY");
  const [startNow, setStartNow] = useState(true);
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);

  const selectedWallet = wallets.find((w) => w.id === walletId) || wallets[0];

  const load = () => {
    apiRequest<{ items: Array<Record<string, unknown>> }>("/recurring-payments")
      .then((r) => setItems(r.items))
      .catch(() => {});
  };
  useEffect(load, [realtimeVersion]);

  const create = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedWallet) return;
    setErr(null);
    setMsg(null);
    try {
      const minor = parseMajorToMinorStrict(amount, selectedWallet.currency);
      await apiRequest("/recurring-payments", {
        method: "POST",
        body: {
          recipient_identifier: recipientEmail.trim(),
          source_wallet_id: selectedWallet.id,
          amount_minor: minor,
          currency: selectedWallet.currency,
          frequency,
          start_immediately: startNow,
        },
      });
      setMsg("Recurring payment schedule created.");
      load();
      await refreshAll();
    } catch (e2) {
      setErr(e2 instanceof ApiError || e2 instanceof Error ? e2.message : "Schedule creation failed.");
    }
  };

  const act = async (id: string, action: string) => {
    await apiRequest(`/recurring-payments/${id}/${action}`, { method: "POST" });
    load();
  };

  return (
    <AppLayout title="Recurring Payments & Autopay" subtitle="Automate scheduled multi-currency transfers with duplicate-cycle & failure protection">
      {msg && <div className="alert alert-success">{msg}</div>}
      {err && <div className="alert alert-error">{err}</div>}
      <div className="grid-2" style={{ alignItems: "start" }}>
        <div className="card">
          <h3 style={{ margin: "0 0 12px" }}>Schedule Recurring Transfer</h3>
          <form onSubmit={create} style={{ display: "flex", flexDirection: "column", gap: 12 }}>
            <div>
              <label className="field-label">Recipient (@handle, Phone, or Email)</label>
              <input
                className="input"
                type="text"
                required
                placeholder="@diya or recipient@example.com"
                value={recipientEmail}
                onChange={(e) => setRecipientEmail(e.target.value)}
              />
            </div>
            <div>
              <label className="field-label">Source Wallet</label>
              <select className="select" value={selectedWallet?.id || ""} onChange={(e) => setWalletId(e.target.value)}>
                {wallets.map((w) => (
                  <option key={w.id} value={w.id}>
                    {w.currency} · {w.label} ({w.available_formatted})
                  </option>
                ))}
              </select>
            </div>
            <div className="grid-2">
              <div>
                <label className="field-label">Amount ({selectedWallet?.currency || "INR"})</label>
                <input
                  className="input tabular"
                  type="number"
                  step={stepForCurrency(selectedWallet?.currency || "INR")}
                  min={stepForCurrency(selectedWallet?.currency || "INR")}
                  value={amount}
                  onChange={(e) => setAmount(e.target.value)}
                />
              </div>
              <div>
                <label className="field-label">Frequency</label>
                <select className="select" value={frequency} onChange={(e) => setFrequency(e.target.value)}>
                  <option value="DAILY">DAILY</option>
                  <option value="WEEKLY">WEEKLY</option>
                  <option value="MONTHLY">MONTHLY</option>
                </select>
              </div>
            </div>
            <label style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 13 }}>
              <input type="checkbox" checked={startNow} onChange={(e) => setStartNow(e.target.checked)} />
              Send First Payment Immediately
            </label>
            <button className="btn btn-primary" type="submit">Create Schedule</button>
          </form>
        </div>
        <div className="card">
          <h3 style={{ margin: "0 0 12px" }}>Scheduled Transfers</h3>
          {items.length === 0 ? (
            <div className="surface-inset" style={{ padding: 14, color: "var(--text-muted)", fontSize: 13 }}>No autopay schedules yet.</div>
          ) : (
            items.map((r) => (
              <div key={String(r.id)} style={{ padding: 12, borderBottom: "1px solid var(--border-subtle)" }}>
                <div style={{ display: "flex", justifyContent: "space-between" }}>
                  <strong>{String(r.recipient_name || r.recipient_email)}</strong>
                  <StatusBadge status={String(r.status)} />
                </div>
                <div className="tabular" style={{ fontSize: 15, fontWeight: 700, margin: "4px 0" }}>
                  {String(r.amount_formatted)} · {String(r.frequency)} (Runs: {String(r.execution_count)})
                </div>
                {Boolean(r.last_error) && (
                  <div className="alert alert-warning" style={{ padding: "6px 10px", fontSize: 12, marginBottom: 8 }}>
                    Autopay notice ({Number(r.consecutive_failures || 0)}/3 fails): {String(r.last_error)}
                  </div>
                )}
                <div style={{ display: "flex", gap: 8 }}>
                  {r.status === "ACTIVE" && <button className="btn btn-secondary" style={{ padding: "4px 10px", fontSize: 12 }} onClick={() => act(String(r.id), "pause")}>Pause</button>}
                  {r.status === "PAUSED" && <button className="btn btn-primary" style={{ padding: "4px 10px", fontSize: 12 }} onClick={() => act(String(r.id), "resume")}>Resume</button>}
                  {r.status !== "CANCELLED" && <button className="btn btn-danger" style={{ padding: "4px 10px", fontSize: 12 }} onClick={() => act(String(r.id), "cancel")}>Cancel</button>}
                </div>
              </div>
            ))
          )}
        </div>
      </div>
    </AppLayout>
  );
};

export const DisputesPage: React.FC = () => {
  const { realtimeVersion } = useAuth();
  const [items, setItems] = useState<Array<Record<string, unknown>>>([]);
  const [evidenceTitle, setEvidenceTitle] = useState<Record<string, string>>({});
  const [evidenceUrl, setEvidenceUrl] = useState<Record<string, string>>({});
  const [err, setErr] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);

  const loadDisputes = () => {
    apiRequest<{ items: Array<Record<string, unknown>> }>("/disputes")
      .then((r) => setItems(r.items))
      .catch(() => {});
  };

  useEffect(() => {
    loadDisputes();
  }, [realtimeVersion]);

  const attachEvidence = async (disputeId: string) => {
    setErr(null);
    setMsg(null);
    const title = (evidenceTitle[disputeId] || "").trim();
    if (title.length < 2) {
      setErr("Enter an evidence title (at least 2 characters).");
      return;
    }
    try {
      await apiRequest(`/disputes/${disputeId}/evidence`, {
        method: "POST",
        body: {
          title,
          attachment_url: (evidenceUrl[disputeId] || "").trim() || null,
        },
      });
      setEvidenceTitle((p) => ({ ...p, [disputeId]: "" }));
      setEvidenceUrl((p) => ({ ...p, [disputeId]: "" }));
      setMsg("Supporting evidence attached to dispute record.");
      loadDisputes();
    } catch (e2) {
      setErr(e2 instanceof ApiError ? e2.message : "Could not attach dispute evidence.");
    }
  };

  return (
    <AppLayout title="Help & Transaction Disputes" subtitle="Track disputes raised against payments or withdrawals and attach evidence">
      <div className="card">
        {err && <div className="alert alert-error">{err}</div>}
        {msg && <div className="alert alert-success">{msg}</div>}
        <p style={{ color: "var(--text-secondary)", fontSize: 13.5, marginTop: 0 }}>
          To raise a new dispute, open any transaction in <Link to="/transactions" style={{ color: "var(--text-accent)", textDecoration: "underline", fontWeight: 600 }}>Ledger & Statements</Link> and submit the dispute form.
        </p>
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr><th>Reference</th><th>Reason & Evidence</th><th>Description</th><th>Status</th><th>Resolution Note</th></tr>
            </thead>
            <tbody>
              {items.map((d) => {
                const did = String(d.id);
                const st = String(d.status);
                const evItems = (d.evidence_items as Array<Record<string, unknown>>) || [];
                const canAttach = st === "OPEN" || st === "UNDER_REVIEW";
                return (
                  <tr key={did}>
                    <td className="mono" style={{ color: "var(--text-accent)", fontWeight: 600 }}>{String(d.reference)}</td>
                    <td>
                      <div>{String(d.reason_code)}</div>
                      <div style={{ fontSize: 11.5, color: "var(--text-muted)", marginTop: 4 }}>
                        Evidence attachments: {evItems.length}
                      </div>
                      {canAttach && (
                        <div style={{ display: "flex", gap: 6, marginTop: 6, flexWrap: "wrap" }}>
                          <input
                            className="input"
                            style={{ width: 140, padding: "4px 8px", fontSize: 11.5 }}
                            placeholder="Evidence title"
                            value={evidenceTitle[did] || ""}
                            onChange={(e) => setEvidenceTitle((p) => ({ ...p, [did]: e.target.value }))}
                          />
                          <input
                            className="input"
                            style={{ width: 160, padding: "4px 8px", fontSize: 11.5 }}
                            placeholder="https://... or /receipt/..."
                            value={evidenceUrl[did] || ""}
                            onChange={(e) => setEvidenceUrl((p) => ({ ...p, [did]: e.target.value }))}
                          />
                          <button type="button" className="btn btn-secondary" style={{ padding: "4px 8px", fontSize: 11.5 }} onClick={() => attachEvidence(did)}>
                            Attach
                          </button>
                        </div>
                      )}
                    </td>
                    <td>{String(d.description)}</td>
                    <td><StatusBadge status={st} /></td>
                    <td>{String(d.resolution_note || "-")}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </div>
    </AppLayout>
  );
};


export const SecurityAndProfilePage: React.FC<{ mode: "security" | "profile" }> = ({ mode }) => {
  const { user, refreshAll } = useAuth();
  const [sessions, setSessions] = useState<ActiveSessionItem[]>([]);
  const [mfaSecret, setMfaSecret] = useState<string | null>(null);
  const [totpCode, setTotpCode] = useState("");
  const [curPwd, setCurPwd] = useState("");
  const [newPwd, setNewPwd] = useState("");
  const [pinValue, setPinValue] = useState("");
  const [pinConfirmAuth, setPinConfirmAuth] = useState("");
  const [pinRequire, setPinRequire] = useState(true);
  const [fullName, setFullName] = useState(user?.full_name || "");
  const [payHandle, setPayHandle] = useState(user?.pay_handle || "");
  const [otpInput, setOtpInput] = useState("");
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);

  const loadSessions = () => {
    apiRequest<{ items: ActiveSessionItem[] }>("/security/sessions")
      .then((r) => setSessions(r.items))
      .catch(() => {});
  };
  useEffect(loadSessions, []);

  useEffect(() => {
    if (user) {
      setFullName(user.full_name);
      setPayHandle(user.pay_handle || "");
    }
  }, [user]);

  const setupMfa = async () => {
    const r = await apiRequest<{ secret: string }>("/auth/mfa/setup", { method: "POST" });
    setMfaSecret(r.secret);
  };
  const enableMfa = async (e: React.FormEvent) => {
    e.preventDefault();
    setErr(null);
    try {
      await apiRequest("/auth/mfa/enable", { method: "POST", body: { code: totpCode } });
      setMsg("TOTP MFA enabled!");
      setMfaSecret(null);
      await refreshAll();
    } catch (e2) {
      setErr(e2 instanceof ApiError ? e2.message : "Invalid code.");
    }
  };

  const changePwd = async (e: React.FormEvent) => {
    e.preventDefault();
    setErr(null);
    try {
      await apiRequest("/auth/change-password", { method: "POST", body: { current_password: curPwd, new_password: newPwd } });
      setMsg("Password changed and other device sessions revoked.");
      setCurPwd("");
      setNewPwd("");
    } catch (e2) {
      setErr(e2 instanceof ApiError ? e2.message : "Password change failed.");
    }
  };

  const savePin = async (e: React.FormEvent) => {
    e.preventDefault();
    setErr(null);
    setMsg(null);
    try {
      await apiRequest("/auth/pin/setup", {
        method: "POST",
        body: {
          pin: pinValue.trim(),
          current_password: pinConfirmAuth,
          enable_for_payments: pinRequire,
        },
      });
      setPinValue("");
      setPinConfirmAuth("");
      await refreshAll();
      setMsg("Wallet Transaction PIN updated.");
    } catch (e2) {
      setErr(e2 instanceof ApiError ? e2.message : "Could not save Transaction PIN.");
    }
  };

  const devOtps = sessionStorage.getItem("nexora_dev_otps");

  return (
    <AppLayout title={mode === "security" ? "Security & Devices" : "Profile & Verification"} subtitle="Manage your @handle, Transaction PIN, 2FA authenticator, contact verification, and active sessions">
      {msg && <div className="alert alert-success">{msg}</div>}
      {err && <div className="alert alert-error">{err}</div>}
      {mode === "profile" ? (
        <div className="grid-2" style={{ alignItems: "start" }}>
          <div className="card">
            <h3 style={{ margin: "0 0 12px" }}>Personal Information &amp; Pay Handle</h3>
            <form
              onSubmit={async (e) => {
                e.preventDefault();
                setErr(null);
                setMsg(null);
                try {
                  await apiRequest("/users/me", {
                    method: "PATCH",
                    body: {
                      full_name: fullName,
                      pay_handle: payHandle.trim() || undefined,
                    },
                  });
                  await refreshAll();
                  setMsg("Profile and @handle updated.");
                } catch (e2) {
                  setErr(e2 instanceof ApiError ? e2.message : "Profile update failed.");
                }
              }}
              style={{ display: "flex", flexDirection: "column", gap: 12 }}
            >
              <div>
                <label className="field-label">Full Name</label>
                <input className="input" value={fullName} onChange={(e) => setFullName(e.target.value)} />
              </div>
              <div>
                <label className="field-label">NexaPay Handle (@username for instant transfers &amp; QR)</label>
                <input className="input mono" placeholder="e.g. aarav.sharma" value={payHandle} onChange={(e) => setPayHandle(e.target.value)} />
              </div>
              <div>
                <label className="field-label">Email</label>
                <input className="input" disabled value={user?.email || ""} />
              </div>
              <div>
                <label className="field-label">Phone</label>
                <input className="input" disabled value={user?.phone || ""} />
              </div>
              <button className="btn btn-primary" type="submit">Save Profile</button>
            </form>
          </div>
          <div className="card">
            <h3 style={{ margin: "0 0 12px" }}>Email & Phone Verification</h3>
            <div style={{ display: "flex", gap: 8, marginBottom: 12 }}>
              <StatusBadge status={user?.email_verified ? "EMAIL_VERIFIED" : "EMAIL_PENDING"} />
              <StatusBadge status={user?.phone_verified ? "PHONE_VERIFIED" : "PHONE_PENDING"} />
            </div>
            {devOtps && <div className="alert alert-info mono" style={{ fontSize: 12 }}>Dev OTPs: {devOtps}</div>}
            <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginBottom: 10 }}>
              <button
                className="btn btn-secondary"
                style={{ fontSize: 12, padding: "6px 10px" }}
                onClick={async () => {
                  const r = await apiRequest<{ dev_otp?: string }>("/auth/resend-otp?channel=email", { method: "POST" });
                  if (r.dev_otp) sessionStorage.setItem("nexora_dev_otps", JSON.stringify({ email_otp: r.dev_otp }));
                  setMsg(r.dev_otp ? `Email OTP sent (Dev OTP: ${r.dev_otp})` : "Email OTP sent.");
                }}
              >
                Resend Email OTP
              </button>
              <button
                className="btn btn-secondary"
                style={{ fontSize: 12, padding: "6px 10px" }}
                onClick={async () => {
                  const r = await apiRequest<{ dev_otp?: string }>("/auth/resend-otp?channel=phone", { method: "POST" });
                  if (r.dev_otp) sessionStorage.setItem("nexora_dev_otps", JSON.stringify({ phone_otp: r.dev_otp }));
                  setMsg(r.dev_otp ? `Phone OTP sent (Dev OTP: ${r.dev_otp})` : "Phone OTP sent.");
                }}
              >
                Resend Phone OTP
              </button>
            </div>
            <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
              <input className="input mono" style={{ flex: "1 1 160px" }} placeholder="Enter 6-digit OTP" value={otpInput} onChange={(e) => setOtpInput(e.target.value)} />
              <button
                className="btn btn-secondary"
                onClick={async () => {
                  try {
                    await apiRequest("/auth/verify-otp", { method: "POST", body: { channel: "email", otp: otpInput } });
                    await refreshAll();
                    setMsg("Email verified!");
                  } catch (e2) {
                    setErr(e2 instanceof ApiError ? e2.message : "Invalid OTP");
                  }
                }}
              >
                Verify Email
              </button>
              <button
                className="btn btn-primary"
                onClick={async () => {
                  try {
                    await apiRequest("/auth/verify-otp", { method: "POST", body: { channel: "phone", otp: otpInput } });
                    await refreshAll();
                    setMsg("Phone verified!");
                  } catch (e2) {
                    setErr(e2 instanceof ApiError ? e2.message : "Invalid OTP");
                  }
                }}
              >
                Verify Phone
              </button>
            </div>
          </div>
        </div>
      ) : (
        <div className="grid-2" style={{ alignItems: "start" }}>
          <div style={{ display: "flex", flexDirection: "column", gap: 20 }}>
            <div className="card">
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 12 }}>
                <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                  <KeyRound size={18} color="#2563eb" />
                  <h3 style={{ margin: 0 }}>Wallet Transaction PIN</h3>
                </div>
                <StatusBadge status={user?.has_transaction_pin ? (user?.require_pin_on_payments ? "PIN_REQUIRED" : "PIN_SET") : "PIN_NOT_SET"} />
              </div>
              <p style={{ fontSize: 12.5, color: "var(--text-secondary)", marginTop: 0 }}>
                Authorize outgoing transfers, merchant payments, FX swaps, and bank payouts with a fast 4–6 digit Wallet PIN.
              </p>
              <form onSubmit={savePin} style={{ display: "flex", flexDirection: "column", gap: 10 }}>
                <div className="grid-2">
                  <input
                    className="input mono"
                    type="password"
                    inputMode="numeric"
                    maxLength={6}
                    required
                    placeholder="New 4-6 digit PIN"
                    value={pinValue}
                    onChange={(e) => setPinValue(e.target.value.replace(/\D/g, "").slice(0, 6))}
                  />
                  <input
                    className="input"
                    type="password"
                    required
                    placeholder="Account password to authorize"
                    value={pinConfirmAuth}
                    onChange={(e) => setPinConfirmAuth(e.target.value)}
                  />
                </div>
                <label style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 12.5 }}>
                  <input type="checkbox" checked={pinRequire} onChange={(e) => setPinRequire(e.target.checked)} />
                  Require Transaction PIN for every outgoing payment
                </label>
                <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                  <button className="btn btn-primary" type="submit">
                    {user?.has_transaction_pin ? "Update Transaction PIN" : "Set Transaction PIN"}
                  </button>
                  {user?.has_transaction_pin && (
                    <button
                      type="button"
                      className="btn btn-secondary"
                      onClick={async () => {
                        if (!pinConfirmAuth) {
                          setErr("Enter your account password above to toggle payment PIN enforcement.");
                          return;
                        }
                        try {
                          await apiRequest("/auth/pin/toggle", {
                            method: "POST",
                            body: {
                              require_pin_on_payments: !user.require_pin_on_payments,
                              password: pinConfirmAuth,
                            },
                          });
                          setPinConfirmAuth("");
                          await refreshAll();
                          setMsg(`Payment PIN enforcement ${!user.require_pin_on_payments ? "enabled" : "disabled"}.`);
                        } catch (e2) {
                          setErr(e2 instanceof ApiError ? e2.message : "Toggle failed.");
                        }
                      }}
                    >
                      {user.require_pin_on_payments ? "Disable Payment PIN Prompt" : "Enable Payment PIN Prompt"}
                    </button>
                  )}
                </div>
              </form>
            </div>

            <div className="card">
              <h3 style={{ margin: "0 0 12px" }}>Two-Factor Authentication (TOTP) &amp; Password</h3>
            <div style={{ marginBottom: 16 }}>
              <div style={{ display: "flex", alignItems: "center", gap: 10, marginBottom: 10 }}>
                <ShieldCheck size={18} color="#047857" />
                <span>MFA Status: <strong>{user?.mfa_enabled ? "ENABLED" : "DISABLED"}</strong></span>
              </div>
              {!user?.mfa_enabled && !mfaSecret && (
                <button className="btn btn-secondary" onClick={setupMfa}>Configure Authenticator MFA</button>
              )}
              {user?.mfa_enabled && (
                <form
                  onSubmit={async (e) => {
                    e.preventDefault();
                    setErr(null);
                    try {
                      await apiRequest("/auth/mfa/disable", { method: "POST", body: { code: totpCode } });
                      setMsg("MFA disabled.");
                      setTotpCode("");
                      await refreshAll();
                    } catch (e2) {
                      setErr(e2 instanceof ApiError ? e2.message : "Invalid TOTP code.");
                    }
                  }}
                  style={{ display: "flex", gap: 8, marginTop: 8 }}
                >
                  <input className="input mono" placeholder="Enter TOTP to disable" value={totpCode} onChange={(e) => setTotpCode(e.target.value)} />
                  <button className="btn btn-danger" type="submit">Disable MFA</button>
                </form>
              )}
              {mfaSecret && (
                <form onSubmit={enableMfa} style={{ display: "flex", flexDirection: "column", gap: 10 }}>
                  <div className="surface-inset" style={{ padding: 14, display: "flex", flexDirection: "column", alignItems: "center", gap: 10 }}>
                    <QrCodeBox
                      value={`otpauth://totp/NexaPay:${encodeURIComponent(user?.email || "account")}?secret=${mfaSecret}&issuer=NexaPay`}
                      size={156}
                      caption="Scan with Google Authenticator or Authy"
                    />
                    <div className="mono" style={{ fontSize: 11.5, color: "var(--text-secondary)", textAlign: "center" }}>
                      Manual Secret: <strong>{mfaSecret}</strong>
                    </div>
                  </div>
                  <div style={{ display: "flex", gap: 8 }}>
                    <input className="input mono" placeholder="6-digit code" value={totpCode} onChange={(e) => setTotpCode(e.target.value)} />
                    <button className="btn btn-primary" type="submit">Enable MFA</button>
                  </div>
                </form>
              )}
            </div>
            <form onSubmit={changePwd} style={{ display: "flex", flexDirection: "column", gap: 10 }}>
              <input className="input" type="password" required placeholder="Current Password" value={curPwd} onChange={(e) => setCurPwd(e.target.value)} />
              <input className="input" type="password" required minLength={8} placeholder="New Password" value={newPwd} onChange={(e) => setNewPwd(e.target.value)} />
              <button className="btn btn-secondary" type="submit">Update Password</button>
            </form>
          </div>
          </div>

          <div className="card">
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 12 }}>
              <h3 style={{ margin: 0 }}>Active Device Sessions</h3>
              <button
                className="btn btn-danger"
                style={{ padding: "5px 10px", fontSize: 12 }}
                onClick={async () => {
                  await apiRequest("/security/sessions/revoke-others", { method: "POST" });
                  loadSessions();
                }}
              >
                Revoke Other Devices
              </button>
            </div>
            {sessions.map((s) => (
              <div key={s.id} style={{ padding: 10, borderBottom: "1px solid var(--border-subtle)", display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                <div>
                  <div style={{ fontWeight: 600, fontSize: 13 }}>{s.device_name} {s.is_current && <span className="badge badge-success">CURRENT</span>}</div>
                  <div style={{ fontSize: 11.5, color: "var(--text-muted)" }}>IP: {s.ip_address || "local"} · Created {new Date(s.created_at).toLocaleString()}</div>
                </div>
                {!s.is_current && (
                  <button
                    className="btn btn-danger"
                    style={{ padding: "4px 10px", fontSize: 11.5 }}
                    onClick={async () => {
                      await apiRequest(`/security/sessions/${s.id}`, { method: "DELETE" });
                      loadSessions();
                    }}
                  >
                    Revoke
                  </button>
                )}
              </div>
            ))}
          </div>
        </div>
      )}
    </AppLayout>
  );
};
