import React, { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { Copy, QrCode, RefreshCw, Send } from "lucide-react";
import { AppLayout } from "../components/Layout";
import { parseMajorToMinorStrict, StatusBadge } from "../components/StatusBadge";
import { StepUpModal } from "../components/StepUpModal";
import { useAuth } from "../context/AuthContext";
import { apiRequest, ApiError, newIdempotencyKey } from "../services/api";
import type { MerchantItem, PaymentMethod, PaymentRequestItem } from "../types";

export const AddMoneyPage: React.FC = () => {
  const { wallets, refreshAll } = useAuth();
  const [walletId, setWalletId] = useState("");
  const [amount, setAmount] = useState("2000");
  const [methodType, setMethodType] = useState("BANK_ACCOUNT");
  const [simMode, setSimMode] = useState("SUCCESS");
  const [methods, setMethods] = useState<PaymentMethod[]>([]);
  const [pmLabel, setPmLabel] = useState("Axis Bank Savings");
  const [pmMask, setPmMask] = useState("AXIS •••• 3104");
  const [idemKey, setIdemKey] = useState(newIdempotencyKey);
  const [result, setResult] = useState<Record<string, unknown> | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const loadMethods = () => {
    apiRequest<{ items: PaymentMethod[] }>("/funding/payment-methods")
      .then((r) => setMethods(r.items))
      .catch(() => {});
  };
  useEffect(loadMethods, []);

  const selectedWallet = wallets.find((w) => w.id === walletId) || wallets[0];

  const handleFund = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedWallet) return;
    setErr(null);
    setResult(null);
    setLoading(true);
    try {
      const minor = parseMajorToMinorStrict(amount, selectedWallet.currency);
      const res = await apiRequest<Record<string, unknown>>("/funding", {
        method: "POST",
        idempotencyKey: idemKey,
        body: {
          wallet_id: selectedWallet.id,
          amount_minor: minor,
          currency: selectedWallet.currency,
          method_type: methodType,
          sim_mode: simMode,
        },
      });
      setResult(res);
      await refreshAll();
    } catch (e2) {
      setErr(e2 instanceof ApiError || e2 instanceof Error ? e2.message : "Funding request failed.");
    } finally {
      setLoading(false);
    }
  };

  const addMethod = async (e: React.FormEvent) => {
    e.preventDefault();
    try {
      await apiRequest("/funding/payment-methods", {
        method: "POST",
        body: { method_type: methodType, label: pmLabel, masked_identifier: pmMask },
      });
      loadMethods();
    } catch (e2) {
      setErr(e2 instanceof ApiError ? e2.message : "Failed to link method.");
    }
  };

  return (
    <AppLayout title="Add Money" subtitle="Fund your wallet securely via linked bank account, card, or UPI">
      <div className="grid-2" style={{ alignItems: "start" }}>
        <div className="card">
          <h3 style={{ margin: "0 0 14px" }}>Deposit Funds</h3>
          {err && <div className="alert alert-error">{err}</div>}
          {result && (() => {
            const st = String(result.status || "").toUpperCase();
            const alertClass =
              st === "SUCCEEDED" ? "alert-success" : st === "FAILED" ? "alert-error" : "alert-warning";
            return (
              <div className={`alert ${alertClass}`}>
                Funding <span className="mono">{String(result.reference)}</span> · Status:{" "}
                <strong>{st}</strong> ({String(result.amount_formatted)})
                {result.idempotent_replay ? " · Safe duplicate replay" : ""}
                {st === "UNKNOWN" || st === "PENDING" || st === "PROCESSING" ? (
                  <div style={{ fontSize: 12, marginTop: 4 }}>
                    Awaiting final settlement confirmation — keep the same idempotency key on retry to avoid double charges.
                  </div>
                ) : null}
              </div>
            );
          })()}
          <form onSubmit={handleFund} style={{ display: "flex", flexDirection: "column", gap: 12 }}>
            <div>
              <label className="field-label">Destination Wallet</label>
              <select className="select" value={selectedWallet?.id || ""} onChange={(e) => setWalletId(e.target.value)}>
                {wallets.map((w) => (
                  <option key={w.id} value={w.id}>
                    {w.currency} · {w.label} ({w.available_formatted})
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label className="field-label">Amount ({selectedWallet?.currency || "INR"})</label>
              <input className="input tabular" type="number" step="0.01" min="1" value={amount} onChange={(e) => setAmount(e.target.value)} />
            </div>
            <div className="grid-2">
              <div>
                <label className="field-label">Payment Channel</label>
                <select className="select" value={methodType} onChange={(e) => setMethodType(e.target.value)}>
                  <option value="BANK_ACCOUNT">Bank Transfer</option>
                  <option value="DEBIT_CARD">Debit Card</option>
                  <option value="UPI_GATEWAY">UPI / Instant Bank</option>
                </select>
              </div>
              <div>
                <label className="field-label">Settlement Mode</label>
                <select className="select" value={simMode} onChange={(e) => setSimMode(e.target.value)}>
                  <option value="SUCCESS">Instant Confirmation</option>
                  <option value="DELAYED">Delayed Confirmation (1.5s)</option>
                  <option value="FAIL">Declined by Bank</option>
                  <option value="UNKNOWN">Pending Reconciliation Test</option>
                  <option value="TIMEOUT">Gateway Timeout</option>
                  <option value="DUPLICATE_WEBHOOK">Duplicate Callback Test</option>
                </select>
              </div>
            </div>
            <div style={{ display: "flex", gap: 8 }}>
              <button className="btn btn-primary" type="submit" disabled={loading} style={{ flex: 1 }}>
                {loading ? "Processing..." : "Add Funds to Wallet"}
              </button>
              <button
                type="button"
                className="btn btn-secondary"
                onClick={() => {
                  setIdemKey(newIdempotencyKey());
                  setResult(null);
                  setErr(null);
                }}
                title="Generate fresh idempotency key for a new deposit"
              >
                <RefreshCw size={14} /> New Key
              </button>
            </div>
          </form>
        </div>

        <div className="card">
          <h3 style={{ margin: "0 0 14px" }}>Linked Payment Methods</h3>
          <div style={{ display: "flex", flexDirection: "column", gap: 8, marginBottom: 16 }}>
            {methods.length === 0 ? (
              <div className="surface-inset" style={{ padding: 14, color: "var(--text-muted)", fontSize: 13 }}>No linked banks or cards yet. Add one below for faster deposits.</div>
            ) : (
              methods.map((m) => (
                <div
                  key={m.id}
                  style={{
                    display: "flex",
                    justifyContent: "space-between",
                    alignItems: "center",
                    padding: "10px 12px",
                    borderRadius: 10,
                    background: "var(--bg-subtle)",
                    border: "1px solid var(--border-subtle)",
                  }}
                >
                  <div>
                    <div style={{ fontWeight: 600, fontSize: 13.5 }}>{m.label}</div>
                    <div className="mono" style={{ fontSize: 12, color: "var(--text-muted)" }}>
                      {m.method_type} · {m.masked_identifier}
                    </div>
                  </div>
                  <StatusBadge status="VERIFIED" />
                </div>
              ))
            )}
          </div>
          <form onSubmit={addMethod} style={{ display: "flex", flexDirection: "column", gap: 10 }}>
            <div className="grid-2">
              <input className="input" placeholder="Bank or Card Label" value={pmLabel} onChange={(e) => setPmLabel(e.target.value)} />
              <input className="input mono" placeholder="e.g. HDFC •••• 1234" value={pmMask} onChange={(e) => setPmMask(e.target.value)} />
            </div>
            <button className="btn btn-secondary" type="submit">
              Link Payment Method
            </button>
          </form>
        </div>
      </div>
    </AppLayout>
  );
};

export const SendMoneyPage: React.FC = () => {
  const { wallets, refreshAll } = useAuth();
  const [recipientEmail, setRecipientEmail] = useState("");
  const [query, setQuery] = useState("");
  const [suggestions, setSuggestions] = useState<Array<{ id: string; full_name: string; email: string }>>([]);
  const [walletId, setWalletId] = useState("");
  const [amount, setAmount] = useState("1500");
  const [description, setDescription] = useState("Rent contribution");
  const [category, setCategory] = useState("TRANSFERS");
  const [idemKey, setIdemKey] = useState(newIdempotencyKey);
  const [lastResult, setLastResult] = useState<Record<string, unknown> | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [stepUpOpen, setStepUpOpen] = useState(false);
  const [stepUpReasons, setStepUpReasons] = useState<string[]>([]);
  const [loading, setLoading] = useState(false);

  const selectedWallet = wallets.find((w) => w.id === walletId) || wallets[0];

  const searchRecipients = async (q: string) => {
    setQuery(q);
    if (q.trim().length < 2) {
      setSuggestions([]);
      return;
    }
    try {
      const res = await apiRequest<{ items: Array<{ id: string; full_name: string; email: string }> }>(
        `/users/lookup?q=${encodeURIComponent(q)}`
      );
      setSuggestions(res.items);
    } catch {
      setSuggestions([]);
    }
  };

  const executeTransfer = async (stepUpToken?: string) => {
    if (!selectedWallet) return;
    setErr(null);
    setLoading(true);
    try {
      const minor = parseMajorToMinorStrict(amount, selectedWallet.currency);
      const res = await apiRequest<Record<string, unknown>>("/transfers", {
        method: "POST",
        idempotencyKey: idemKey,
        stepUpToken,
        body: {
          recipient_email: recipientEmail,
          source_wallet_id: selectedWallet.id,
          amount_minor: minor,
          currency: selectedWallet.currency,
          description,
          category,
        },
      });
      setLastResult(res);
      await refreshAll();
    } catch (e2) {
      if (e2 instanceof ApiError && e2.status === 428) {
        setStepUpReasons((e2.details?.reason_codes as string[]) || ["STEP_UP_REQUIRED"]);
        setStepUpOpen(true);
      } else {
        setErr(e2 instanceof ApiError || e2 instanceof Error ? e2.message : "Transfer failed.");
      }
    } finally {
      setLoading(false);
    }
  };

  return (
    <AppLayout title="Send Money" subtitle="Zero-fee instant wallet transfers with duplicate-payment protection">
      <div className="grid-2" style={{ alignItems: "start" }}>
        <div className="card">
          <h3 style={{ margin: "0 0 14px" }}>Transfer Funds</h3>
          {err && <div className="alert alert-error">{err}</div>}
          {lastResult && (
            <div className="alert alert-success">
              <div>
                <strong>{lastResult.idempotent_replay ? "Duplicate Retry Blocked (No Extra Charge!)" : "Transfer Succeeded"}</strong>
              </div>
              <div className="mono" style={{ fontSize: 12, marginTop: 4 }}>
                Ref: {String(lastResult.reference)} · {String(lastResult.amount_formatted)} ·{" "}
                <Link to={`/transactions/${String(lastResult.transaction_id)}`} style={{ textDecoration: "underline" }}>
                  View Receipt
                </Link>
              </div>
            </div>
          )}

          <div style={{ marginBottom: 12 }}>
            <label className="field-label">Find Recipient (by name or email)</label>
            <input
              className="input"
              placeholder="Search people on NexaPay..."
              value={query}
              onChange={(e) => searchRecipients(e.target.value)}
            />
            {suggestions.length > 0 && (
              <div style={{ display: "flex", flexWrap: "wrap", gap: 6, marginTop: 6 }}>
                {suggestions.map((u) => (
                  <button
                    key={u.id}
                    type="button"
                    className="btn btn-secondary"
                    style={{ padding: "5px 10px", fontSize: 12 }}
                    onClick={() => {
                      setRecipientEmail(u.email);
                      setSuggestions([]);
                    }}
                  >
                    {u.full_name} ({u.email})
                  </button>
                ))}
              </div>
            )}
          </div>

          <form
            onSubmit={(e) => {
              e.preventDefault();
              executeTransfer();
            }}
            style={{ display: "flex", flexDirection: "column", gap: 12 }}
          >
            <div>
              <label className="field-label">Recipient Email</label>
              <input
                className="input"
                type="email"
                required
                placeholder="recipient@example.com"
                value={recipientEmail}
                onChange={(e) => setRecipientEmail(e.target.value)}
              />
            </div>
            <div className="grid-2">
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
              <div>
                <label className="field-label">Amount ({selectedWallet?.currency || "INR"})</label>
                <input className="input tabular" type="number" step="0.01" min="0.01" required value={amount} onChange={(e) => setAmount(e.target.value)} />
              </div>
            </div>
            <div className="grid-2">
              <div>
                <label className="field-label">Note / Description</label>
                <input className="input" value={description} onChange={(e) => setDescription(e.target.value)} />
              </div>
              <div>
                <label className="field-label">Category</label>
                <select className="select" value={category} onChange={(e) => setCategory(e.target.value)}>
                  <option value="TRANSFERS">Transfers</option>
                  <option value="FOOD_DINING">Food & Dining</option>
                  <option value="UTILITIES">Utilities & Rent</option>
                  <option value="TRAVEL">Travel</option>
                  <option value="OTHER">Other</option>
                </select>
              </div>
            </div>

            <div className="surface-inset" style={{ padding: 12 }}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 6 }}>
                <span style={{ fontSize: 11.5, color: "var(--text-muted)", fontWeight: 700 }}>DUPLICATE PROTECTION KEY</span>
                <button type="button" className="btn btn-secondary" style={{ padding: "3px 8px", fontSize: 11 }} onClick={() => setIdemKey(newIdempotencyKey())}>
                  <RefreshCw size={12} /> Rotate Key
                </button>
              </div>
              <input className="input mono" style={{ fontSize: 12 }} value={idemKey} onChange={(e) => setIdemKey(e.target.value)} />
            </div>

            <div style={{ display: "flex", gap: 10 }}>
              <button className="btn btn-primary" type="submit" disabled={loading} style={{ flex: 1 }}>
                <Send size={15} /> {loading ? "Sending..." : "Send Money"}
              </button>
              {lastResult && (
                <button type="button" className="btn btn-amber" onClick={() => executeTransfer()}>
                  Test Duplicate Protection
                </button>
              )}
            </div>
          </form>
        </div>

        <div className="card">
          <h3 style={{ margin: "0 0 12px" }}>Transfer Protection & Speed</h3>
          <ul style={{ margin: 0, paddingLeft: 18, color: "var(--text-secondary)", lineHeight: 1.8, fontSize: 13.5 }}>
            <li><strong>Instant Settlement</strong>: Funds arrive in the recipient’s wallet immediately with zero transfer fees.</li>
            <li><strong>Duplicate Retry Shield</strong>: Network timeouts or accidental double-taps reuse your protection key so you are never charged twice.</li>
            <li><strong>High-Value 2FA Check</strong>: Transfers above your threshold or to a brand-new recipient prompt for step-up verification.</li>
            <li><strong>Permanent Receipt</strong>: Every transfer issues an official PDF receipt and verifiable balance record.</li>
          </ul>
        </div>
      </div>

      <StepUpModal
        open={stepUpOpen}
        reasonCodes={stepUpReasons}
        onClose={() => setStepUpOpen(false)}
        onVerified={(tok) => {
          setStepUpOpen(false);
          executeTransfer(tok);
        }}
      />
    </AppLayout>
  );
};

export const RequestMoneyPage: React.FC = () => {
  const { user, refreshAll } = useAuth();
  const [items, setItems] = useState<PaymentRequestItem[]>([]);
  const [payerEmail, setPayerEmail] = useState("");
  const [amount, setAmount] = useState("500");
  const [description, setDescription] = useState("Shared dinner split");
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);

  const load = () => {
    apiRequest<{ items: PaymentRequestItem[] }>("/payment-requests")
      .then((r) => setItems(r.items))
      .catch(() => {});
  };
  useEffect(load, []);

  const createReq = async (e: React.FormEvent) => {
    e.preventDefault();
    setErr(null);
    setMsg(null);
    try {
      const minor = parseMajorToMinorStrict(amount, "INR");
      await apiRequest("/payment-requests", {
        method: "POST",
        body: { payer_email: payerEmail, amount_minor: minor, currency: "INR", description },
      });
      setMsg("Payment request sent.");
      load();
    } catch (e2) {
      setErr(e2 instanceof ApiError || e2 instanceof Error ? e2.message : "Failed to send request.");
    }
  };

  const act = async (id: string, action: "accept" | "decline" | "cancel") => {
    setErr(null);
    setMsg(null);
    try {
      await apiRequest(`/payment-requests/${id}/${action}`, {
        method: "POST",
        idempotencyKey: action === "accept" ? newIdempotencyKey() : undefined,
      });
      setMsg(`Payment request ${action}ed.`);
      load();
      await refreshAll();
    } catch (e2) {
      setErr(e2 instanceof ApiError ? e2.message : "Action failed.");
    }
  };

  return (
    <AppLayout title="Request Money" subtitle="Create, accept, decline, or cancel peer-to-peer payment requests">
      {msg && <div className="alert alert-success">{msg}</div>}
      {err && <div className="alert alert-error">{err}</div>}
      <div className="grid-2">
        <div className="card">
          <h3 style={{ margin: "0 0 12px" }}>New Payment Request</h3>
          <form onSubmit={createReq} style={{ display: "flex", flexDirection: "column", gap: 12 }}>
            <div>
              <label className="field-label">Payer Email</label>
              <input className="input" type="email" required placeholder="payer@example.com" value={payerEmail} onChange={(e) => setPayerEmail(e.target.value)} />
            </div>
            <div>
              <label className="field-label">Amount (INR)</label>
              <input className="input tabular" type="number" step="0.01" min="1" required value={amount} onChange={(e) => setAmount(e.target.value)} />
            </div>
            <div>
              <label className="field-label">Description</label>
              <input className="input" value={description} onChange={(e) => setDescription(e.target.value)} />
            </div>
            <button className="btn btn-primary" type="submit">Send Request</button>
          </form>
        </div>

        <div className="card">
          <h3 style={{ margin: "0 0 12px" }}>Incoming & Outgoing Requests</h3>
          <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
            {items.length === 0 ? (
              <div style={{ color: "var(--text-muted)" }}>No payment requests yet.</div>
            ) : (
              items.map((pr) => {
                const isPayer = pr.payer_user_id === user?.id;
                return (
                  <div key={pr.id} className="surface-inset" style={{ padding: 12 }}>
                    <div style={{ display: "flex", justifyContent: "space-between", marginBottom: 6 }}>
                      <span className="mono" style={{ fontSize: 12, color: "var(--text-accent)", fontWeight: 600 }}>{pr.reference}</span>
                      <StatusBadge status={pr.status} />
                    </div>
                    <div style={{ fontWeight: 700, fontSize: 16 }} className="tabular">{pr.amount_formatted}</div>
                    <div style={{ fontSize: 12.5, color: "var(--text-secondary)", marginBottom: 8 }}>
                      {isPayer ? `From ${pr.requester_name}` : `To ${pr.payer_name}`} · {pr.description}
                    </div>
                    {pr.status === "PENDING" && (
                      <div style={{ display: "flex", gap: 8 }}>
                        {isPayer ? (
                          <>
                            <button className="btn btn-primary" style={{ padding: "5px 12px", fontSize: 12 }} onClick={() => act(pr.id, "accept")}>
                              Accept & Pay
                            </button>
                            <button className="btn btn-danger" style={{ padding: "5px 12px", fontSize: 12 }} onClick={() => act(pr.id, "decline")}>
                              Decline
                            </button>
                          </>
                        ) : (
                          <button className="btn btn-secondary" style={{ padding: "5px 12px", fontSize: 12 }} onClick={() => act(pr.id, "cancel")}>
                            Cancel
                          </button>
                        )}
                      </div>
                    )}
                  </div>
                );
              })
            )}
          </div>
        </div>
      </div>
    </AppLayout>
  );
};

export const WithdrawPage: React.FC = () => {
  const { wallets, refreshAll } = useAuth();
  const [walletId, setWalletId] = useState("");
  const [amount, setAmount] = useState("1000");
  const [simMode, setSimMode] = useState("SUCCESS");
  const [idemKey, setIdemKey] = useState(newIdempotencyKey);
  const [result, setResult] = useState<Record<string, unknown> | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const selectedWallet = wallets.find((w) => w.id === walletId) || wallets[0];

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedWallet) return;
    setErr(null);
    setResult(null);
    setLoading(true);
    try {
      const minor = parseMajorToMinorStrict(amount, selectedWallet.currency);
      const res = await apiRequest<Record<string, unknown>>("/withdrawals", {
        method: "POST",
        idempotencyKey: idemKey,
        body: {
          wallet_id: selectedWallet.id,
          amount_minor: minor,
          currency: selectedWallet.currency,
          sim_mode: simMode,
        },
      });
      setResult(res);
      await refreshAll();
    } catch (e2) {
      setErr(e2 instanceof ApiError || e2 instanceof Error ? e2.message : "Withdrawal failed.");
    } finally {
      setLoading(false);
    }
  };

  return (
    <AppLayout title="Withdraw to Bank" subtitle="Transfer available funds safely to your linked bank account">
      <div className="grid-2" style={{ alignItems: "start" }}>
        <div className="card">
          <h3 style={{ margin: "0 0 14px" }}>Bank Payout</h3>
          {err && <div className="alert alert-error">{err}</div>}
          {result && (() => {
            const st = String(result.status || "").toUpperCase();
            const alertClass =
              st === "SUCCEEDED" ? "alert-success" : st === "FAILED" ? "alert-error" : "alert-warning";
            return (
              <div className={`alert ${alertClass}`}>
                Withdrawal <span className="mono">{String(result.reference)}</span> · Status:{" "}
                <strong>{st}</strong> · Hold Status: <strong>{String(result.hold_status)}</strong>
                {st === "UNKNOWN" || st === "PENDING" || st === "PROCESSING" ? (
                  <div style={{ fontSize: 12, marginTop: 4 }}>
                    Hold remains active until bank confirmation or automated reconciliation confirms final state.
                  </div>
                ) : null}
              </div>
            );
          })()}
          <form onSubmit={submit} style={{ display: "flex", flexDirection: "column", gap: 12 }}>
            <div>
              <label className="field-label">Source Wallet</label>
              <select className="select" value={selectedWallet?.id || ""} onChange={(e) => setWalletId(e.target.value)}>
                {wallets.map((w) => (
                  <option key={w.id} value={w.id}>
                    {w.currency} · {w.label} (Avail: {w.available_formatted}, Held: {w.held_formatted})
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label className="field-label">Amount ({selectedWallet?.currency || "INR"})</label>
              <input className="input tabular" type="number" step="0.01" min="1" required value={amount} onChange={(e) => setAmount(e.target.value)} />
            </div>
            <div>
              <label className="field-label">Payout Settlement Mode</label>
              <select className="select" value={simMode} onChange={(e) => setSimMode(e.target.value)}>
                <option value="SUCCESS">Instant Bank Confirmation</option>
                <option value="FAIL">Bank Decline (Auto-Release Hold)</option>
                <option value="DELAYED">Delayed Clearing (Hold Active 1.5s)</option>
                <option value="TIMEOUT">Gateway Timeout (Pending Reconciliation)</option>
              </select>
            </div>
            <div style={{ display: "flex", gap: 8 }}>
              <button className="btn btn-primary" type="submit" disabled={loading} style={{ flex: 1 }}>
                {loading ? "Processing Payout..." : "Withdraw to Bank"}
              </button>
              <button
                type="button"
                className="btn btn-secondary"
                onClick={() => {
                  setIdemKey(newIdempotencyKey());
                  setResult(null);
                  setErr(null);
                }}
              >
                <RefreshCw size={14} /> New Key
              </button>
            </div>
          </form>
        </div>
        <div className="card">
          <h3 style={{ margin: "0 0 12px" }}>How Withdrawal Holds Protect You</h3>
          <p style={{ fontSize: 13.5, color: "var(--text-secondary)", lineHeight: 1.7 }}>
            When you initiate a bank payout, NexaPay temporarily reserves the requested amount under{" "}
            <strong>Held Balance</strong> while your bank processes the transfer.
          </p>
          <p style={{ fontSize: 13.5, color: "var(--text-secondary)", lineHeight: 1.7 }}>
            As soon as the bank confirms receipt, the payout completes. If the bank cannot accept the transfer, your reserved funds automatically return to <strong>Available</strong> balance.
          </p>
        </div>
      </div>
    </AppLayout>
  );
};

export const MerchantsPage: React.FC = () => {
  const { refreshAll } = useAuth();
  const [merchants, setMerchants] = useState<MerchantItem[]>([]);
  const [selectedMerchantId, setSelectedMerchantId] = useState("");
  const [payAmount, setPayAmount] = useState("500");
  const [linkRef, setLinkRef] = useState("");
  const [bizName, setBizName] = useState("");
  const [qrAmount, setQrAmount] = useState("750");
  const [createdQr, setCreatedQr] = useState<{ reference: string; qr_payload: string } | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);

  const load = () => {
    apiRequest<{ items: MerchantItem[] }>("/merchants")
      .then((r) => {
        setMerchants(r.items);
        if (!selectedMerchantId && r.items[0]) setSelectedMerchantId(r.items[0].id);
      })
      .catch(() => {});
  };
  useEffect(load, []);

  const payMerchant = async (e: React.FormEvent) => {
    e.preventDefault();
    setErr(null);
    setMsg(null);
    try {
      const body = linkRef.trim()
        ? { payment_link_reference: linkRef.trim() }
        : {
            merchant_id: selectedMerchantId,
            amount_minor: parseMajorToMinorStrict(payAmount, "INR"),
            currency: "INR",
          };
      const res = await apiRequest<Record<string, unknown>>("/merchant-payments", {
        method: "POST",
        idempotencyKey: newIdempotencyKey(),
        body,
      });
      setMsg(`Paid ${String(res.amount_formatted)} to ${String(res.business_name)} (${String(res.reference)})`);
      load();
      await refreshAll();
    } catch (e2) {
      setErr(e2 instanceof ApiError || e2 instanceof Error ? e2.message : "Merchant payment failed.");
    }
  };

  const registerMerchant = async (e: React.FormEvent) => {
    e.preventDefault();
    setErr(null);
    try {
      await apiRequest("/merchants", {
        method: "POST",
        body: { business_name: bizName, category: "MERCHANT_RETAIL", currency: "INR" },
      });
      setBizName("");
      setMsg("Merchant storefront and dedicated merchant wallet created.");
      load();
      await refreshAll();
    } catch (e2) {
      setErr(e2 instanceof ApiError ? e2.message : "Registration failed.");
    }
  };

  const generateQrLink = async (merchantId: string) => {
    try {
      const minor = parseMajorToMinorStrict(qrAmount, "INR");
      const res = await apiRequest<{ reference: string; qr_payload: string }>(
        `/merchants/${merchantId}/payment-links`,
        {
          method: "POST",
          body: { amount_minor: minor, currency: "INR", description: "QR Checkout" },
        }
      );
      setCreatedQr(res);
      setLinkRef(res.reference);
    } catch (e2) {
      setErr(e2 instanceof ApiError || e2 instanceof Error ? e2.message : "Failed to generate QR link.");
    }
  };

  const settleMerchant = async (merchantId: string, availMinor: number) => {
    if (availMinor <= 0) return;
    try {
      const res = await apiRequest<Record<string, unknown>>(`/merchants/${merchantId}/settlements`, {
        method: "POST",
        idempotencyKey: newIdempotencyKey(),
        body: { amount_minor: availMinor },
      });
      setMsg(`Settled ${String(res.amount_formatted)} to bank clearing ref ${String(res.bank_reference)}`);
      load();
    } catch (e2) {
      setErr(e2 instanceof ApiError ? e2.message : "Settlement failed.");
    }
  };

  return (
    <AppLayout title="Merchant Payments & Storefront Portal" subtitle="Pay merchants, generate QR links, and settle merchant balances">
      {msg && <div className="alert alert-success">{msg}</div>}
      {err && <div className="alert alert-error">{err}</div>}
      <div className="grid-2" style={{ marginBottom: 22, alignItems: "start" }}>
        <div className="card">
          <h3 style={{ margin: "0 0 14px" }}>Pay a Merchant</h3>
          <form onSubmit={payMerchant} style={{ display: "flex", flexDirection: "column", gap: 12 }}>
            <div>
              <label className="field-label">Select Registered Merchant</label>
              <select className="select" value={selectedMerchantId} onChange={(e) => setSelectedMerchantId(e.target.value)}>
                {merchants.map((m) => (
                  <option key={m.id} value={m.id}>
                    {m.business_name} ({m.merchant_code})
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label className="field-label">Amount (INR)</label>
              <input className="input tabular" type="number" step="0.01" min="1" value={payAmount} onChange={(e) => setPayAmount(e.target.value)} />
            </div>
            <div>
              <label className="field-label">Or Pay via QR Payment Link Reference</label>
              <input className="input mono" placeholder="Optional MPL-... code" value={linkRef} onChange={(e) => setLinkRef(e.target.value)} />
            </div>
            <button className="btn btn-primary" type="submit">Pay Merchant Now</button>
          </form>
        </div>

        <div className="card">
          <h3 style={{ margin: "0 0 14px" }}>Register Merchant Storefront</h3>
          <form onSubmit={registerMerchant} style={{ display: "flex", gap: 10, marginBottom: 18 }}>
            <input className="input" required placeholder="Business Name (e.g. NexaPay Cafe)" value={bizName} onChange={(e) => setBizName(e.target.value)} />
            <button className="btn btn-secondary" type="submit">Onboard</button>
          </form>

          {createdQr && (
            <div className="alert alert-info">
              <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 6 }}>
                <QrCode size={18} color="#1d4ed8" />
                <strong>Active QR Payment Link:</strong> <span className="mono">{createdQr.reference}</span>
              </div>
              <div className="mono" style={{ fontSize: 12, wordBreak: "break-all" }}>
                {createdQr.qr_payload}
              </div>
            </div>
          )}
        </div>
      </div>

      <div className="card">
        <h3 style={{ margin: "0 0 12px" }}>Merchant Directory & Settlement Dashboard</h3>
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th>Code</th>
                <th>Business</th>
                <th>Category</th>
                <th>Status</th>
                <th>Merchant Wallet Balance</th>
                <th>Actions</th>
              </tr>
            </thead>
            <tbody>
              {merchants.map((m) => (
                <tr key={m.id}>
                  <td className="mono" style={{ color: "var(--text-accent)", fontWeight: 600 }}>{m.merchant_code}</td>
                  <td style={{ fontWeight: 600 }}>{m.business_name}</td>
                  <td>{m.category}</td>
                  <td><StatusBadge status={m.status} /></td>
                  <td className="tabular">{m.wallet ? m.wallet.available_formatted : "Private"}</td>
                  <td>
                    {m.is_mine && (
                      <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
                        <input
                          className="input tabular"
                          style={{ width: 90, padding: "5px 8px" }}
                          value={qrAmount}
                          onChange={(e) => setQrAmount(e.target.value)}
                          title="QR Link INR Amount"
                        />
                        <button className="btn btn-secondary" style={{ padding: "5px 10px", fontSize: 12 }} onClick={() => generateQrLink(m.id)}>
                          <Copy size={13} /> Gen QR
                        </button>
                        {m.wallet && m.wallet.available_balance_minor > 0 && (
                          <button
                            className="btn btn-primary"
                            style={{ padding: "5px 10px", fontSize: 12 }}
                            onClick={() => settleMerchant(m.id, m.wallet!.available_balance_minor)}
                          >
                            Settle Bank
                          </button>
                        )}
                      </div>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </AppLayout>
  );
};
