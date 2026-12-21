import React, { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { BookmarkPlus, CheckCircle2, Copy, Plus, QrCode, RefreshCw, ScanLine, Send, Star, Trash2, Users } from "lucide-react";
import { AppLayout } from "../components/Layout";
import { QrCodeBox } from "../components/QrCodeBox";
import { ScanQrModal } from "../components/ScanQrModal";
import { parseMajorToMinorStrict, StatusBadge } from "../components/StatusBadge";
import { StepUpModal } from "../components/StepUpModal";
import { useAuth } from "../context/AuthContext";
import { apiRequest, ApiError } from "../services/api";
import { CURRENCY_CODES, stepForCurrency } from "../utils/currency";
import { loadOrCreateIdempotencyKey, rotateIdempotencyKey } from "../utils/idempotency";
import type {
  BeneficiaryItem,
  MerchantItem,
  MerchantPaymentLinkLookup,
  MerchantSettlementItem,
  PaymentMethod,
  PaymentRequestItem,
} from "../types";

export const AddMoneyPage: React.FC = () => {
  const { wallets, refreshAll, realtimeVersion } = useAuth();
  const [walletId, setWalletId] = useState("");
  const [selectedMethodId, setSelectedMethodId] = useState("");
  const [amount, setAmount] = useState("2000");
  const [methodType, setMethodType] = useState<"BANK_ACCOUNT" | "DEBIT_CARD" | "UPI_GATEWAY">("BANK_ACCOUNT");
  const [simMode, setSimMode] = useState("SUCCESS");
  const [methods, setMethods] = useState<PaymentMethod[]>([]);
  const [pmLabel, setPmLabel] = useState("Axis Bank Savings");
  const [pmMask, setPmMask] = useState("AXIS •••• 3104");
  const [idemKey, setIdemKey] = useState(() => loadOrCreateIdempotencyKey("add-money"));
  const [result, setResult] = useState<Record<string, unknown> | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [syncing, setSyncing] = useState(false);
  const [loading, setLoading] = useState(false);

  const loadMethods = () => {
    apiRequest<{ items: PaymentMethod[] }>("/funding/payment-methods")
      .then((r) => {
        setMethods(r.items);
        if (!selectedMethodId && r.items[0]) {
          const def = r.items.find((m) => m.is_default) || r.items[0];
          setSelectedMethodId(def.id);
          setMethodType(def.method_type);
        }
      })
      .catch(() => {});
  };
  useEffect(loadMethods, []);

  useEffect(() => {
    const txId = result?.transaction_id ? String(result.transaction_id) : "";
    const curStatus = String(result?.status || "").toUpperCase();
    if (!txId || !["PENDING", "PROCESSING"].includes(curStatus)) return;
    apiRequest<Record<string, unknown>>(`/transactions/${txId}`)
      .then((detail) => {
        setResult((prev) => (prev ? { ...prev, status: detail.status } : prev));
      })
      .catch(() => {});
  }, [realtimeVersion]);

  const selectedWallet = wallets.find((w) => w.id === walletId) || wallets[0];

  const handleFund = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedWallet || loading) return;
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
          payment_method_id: selectedMethodId || undefined,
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

  const syncDepositStatus = async () => {
    const txId = result?.transaction_id ? String(result.transaction_id) : "";
    if (!txId) return;
    setSyncing(true);
    try {
      const detail = await apiRequest<Record<string, unknown>>(`/transactions/${txId}/sync-status`, { method: "POST" });
      setResult((prev) => (prev ? { ...prev, status: detail.status } : prev));
      await refreshAll();
    } catch (e2) {
      setErr(e2 instanceof ApiError ? e2.message : "Status sync failed.");
    } finally {
      setSyncing(false);
    }
  };

  const addMethod = async (e: React.FormEvent) => {
    e.preventDefault();
    setErr(null);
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
    <AppLayout title="Add Money" subtitle="Add virtual demo funds via simulated bank account, card, or UPI gateway">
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
                {(st === "UNKNOWN" || st === "PENDING" || st === "PROCESSING") && (
                  <div style={{ fontSize: 12, marginTop: 6, display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                    <span>Awaiting final settlement confirmation — keep the same key on retry to avoid double charges.</span>
                    <button type="button" className="btn btn-secondary" style={{ padding: "4px 9px", fontSize: 11.5 }} disabled={syncing} onClick={syncDepositStatus}>
                      <RefreshCw size={12} /> {syncing ? "Checking..." : "Check Status Now"}
                    </button>
                  </div>
                )}
              </div>
            );
          })()}
          <form onSubmit={handleFund} style={{ display: "flex", flexDirection: "column", gap: 12 }}>
            <div>
              <label className="field-label">Destination Wallet</label>
              <select
                className="select"
                value={selectedWallet?.id || ""}
                onChange={(e) => {
                  setWalletId(e.target.value);
                  if (result) { setIdemKey(rotateIdempotencyKey("add-money")); setResult(null); }
                }}
              >
                {wallets.map((w) => (
                  <option key={w.id} value={w.id}>
                    {w.currency} · {w.label} ({w.available_formatted})
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label className="field-label">Amount ({selectedWallet?.currency || "INR"})</label>
              <input
                className="input tabular"
                type="number"
                step={stepForCurrency(selectedWallet?.currency || "INR")}
                min={stepForCurrency(selectedWallet?.currency || "INR")}
                value={amount}
                onChange={(e) => {
                  setAmount(e.target.value);
                  if (result) { setIdemKey(rotateIdempotencyKey("add-money")); setResult(null); }
                }}
              />
              <div style={{ display: "flex", gap: 6, flexWrap: "wrap", marginTop: 8 }}>
                {["500", "1000", "2500", "5000"].map((preset) => (
                  <button
                    key={preset}
                    type="button"
                    className="btn btn-secondary"
                    style={{ padding: "4px 10px", fontSize: 12 }}
                    onClick={() => {
                      setAmount(preset);
                      if (result) { setIdemKey(rotateIdempotencyKey("add-money")); setResult(null); }
                    }}
                  >
                    +{preset}
                  </button>
                ))}
              </div>
            </div>
            <div>
              <label className="field-label">Payment Channel</label>
              <select
                className="select"
                value={methodType}
                onChange={(e) => setMethodType(e.target.value as "BANK_ACCOUNT" | "DEBIT_CARD" | "UPI_GATEWAY")}
              >
                <option value="BANK_ACCOUNT">Bank Transfer (IMPS / NEFT)</option>
                <option value="DEBIT_CARD">Debit Card (Visa / Mastercard)</option>
                <option value="UPI_GATEWAY">UPI / Instant Bank Rail</option>
              </select>
            </div>
            <details className="surface-inset" style={{ padding: "10px 12px" }}>
              <summary style={{ cursor: "pointer", fontSize: 12, fontWeight: 600, color: "var(--text-secondary)" }}>
                Developer &amp; Gateway Simulation Controls (QA)
              </summary>
              <div style={{ marginTop: 10 }}>
                <label className="field-label">Provider Settlement Mode</label>
                <select className="select" value={simMode} onChange={(e) => setSimMode(e.target.value)}>
                  <option value="SUCCESS">Instant Confirmation</option>
                  <option value="DELAYED">Delayed Confirmation (1.5s Live Webhook)</option>
                  <option value="FAIL">Declined by Bank</option>
                  <option value="UNKNOWN">Pending Reconciliation Test</option>
                  <option value="TIMEOUT">Gateway Timeout</option>
                  <option value="DUPLICATE_WEBHOOK">Duplicate Callback Test</option>
                </select>
              </div>
            </details>
            <div style={{ display: "flex", gap: 8 }}>
              <button className="btn btn-primary" type="submit" disabled={loading} style={{ flex: 1 }}>
                {loading ? "Processing..." : "Add Funds to Wallet"}
              </button>
              <button
                type="button"
                className="btn btn-secondary"
                onClick={() => {
                  setIdemKey(rotateIdempotencyKey("add-money"));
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
              <div className="surface-inset" style={{ padding: 14, color: "var(--text-muted)", fontSize: 13 }}>No linked banks or cards yet. Add one below for faster deposits and withdrawals.</div>
            ) : (
              methods.map((m) => (
                <div
                  key={m.id}
                  onClick={() => {
                    setSelectedMethodId(m.id);
                    setMethodType(m.method_type);
                  }}
                  style={{
                    display: "flex",
                    justifyContent: "space-between",
                    alignItems: "center",
                    padding: "10px 12px",
                    borderRadius: 10,
                    cursor: "pointer",
                    gap: 8,
                    background: selectedMethodId === m.id ? "#eff6ff" : "var(--bg-subtle)",
                    border: `1px solid ${selectedMethodId === m.id ? "var(--border-accent)" : "var(--border-subtle)"}`,
                  }}
                >
                  <div>
                    <div style={{ fontWeight: 600, fontSize: 13.5, display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
                      {m.label}
                      <StatusBadge status={m.verification_status || "SIMULATED"} />
                      {m.is_default && <span className="badge badge-info" style={{ fontSize: 10, padding: "1px 6px" }}>DEFAULT</span>}
                    </div>
                    <div className="mono" style={{ fontSize: 12, color: "var(--text-muted)" }}>
                      {m.method_type} · {m.masked_identifier}
                    </div>
                  </div>
                  <div style={{ display: "flex", gap: 6, alignItems: "center" }} onClick={(ev) => ev.stopPropagation()}>
                    {!m.is_default && (
                      <button
                        type="button"
                        className="btn btn-secondary"
                        style={{ padding: "4px 8px", fontSize: 11 }}
                        onClick={async () => {
                          await apiRequest(`/funding/payment-methods/${m.id}/default`, { method: "POST" });
                          loadMethods();
                        }}
                      >
                        Set Default
                      </button>
                    )}
                    <button
                      type="button"
                      className="btn btn-danger"
                      style={{ padding: "4px 7px" }}
                      title="Remove payment method"
                      onClick={async () => {
                        await apiRequest(`/funding/payment-methods/${m.id}`, { method: "DELETE" });
                        if (selectedMethodId === m.id) setSelectedMethodId("");
                        loadMethods();
                      }}
                    >
                      <Trash2 size={12} />
                    </button>
                  </div>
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
  const [searchParams] = useSearchParams();
  const [contacts, setContacts] = useState<BeneficiaryItem[]>([]);
  const [recipientEmail, setRecipientEmail] = useState(() => searchParams.get("to") || "");
  const [verifiedRecipientName, setVerifiedRecipientName] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [suggestions, setSuggestions] = useState<
    Array<{ id: string; full_name: string; pay_handle?: string | null; masked_email?: string; masked_phone?: string }>
  >([]);
  const [walletId, setWalletId] = useState("");
  const [amount, setAmount] = useState(() => searchParams.get("am") || "1500");
  const [description, setDescription] = useState(() => searchParams.get("note") || "Rent contribution");
  const [category, setCategory] = useState("TRANSFERS");
  const [idemKey, setIdemKey] = useState(() => loadOrCreateIdempotencyKey("send-money"));
  const [lastResult, setLastResult] = useState<Record<string, unknown> | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [contactMsg, setContactMsg] = useState<string | null>(null);
  const [stepUpOpen, setStepUpOpen] = useState(false);
  const [scanOpen, setScanOpen] = useState(false);
  const [stepUpReasons, setStepUpReasons] = useState<string[]>([]);
  const [loading, setLoading] = useState(false);

  const selectedWallet = wallets.find((w) => w.id === walletId) || wallets[0];

  useEffect(() => {
    const urlTo = searchParams.get("to");
    const urlCu = searchParams.get("cu");
    const urlAm = searchParams.get("am");
    if (urlTo) {
      setRecipientEmail(urlTo);
      apiRequest<{ items: Array<{ id: string; full_name: string; pay_handle?: string | null; masked_email?: string }> }>(
        `/users/lookup?q=${encodeURIComponent(urlTo)}`
      )
        .then((r) => {
          if (r.items[0]) setVerifiedRecipientName(r.items[0].full_name);
        })
        .catch(() => {});
    }
    if (urlAm) setAmount(urlAm);
    if (urlCu) {
      const match = wallets.find((w) => w.currency === urlCu.toUpperCase());
      if (match) setWalletId(match.id);
    }
  }, [searchParams, wallets]);

  const loadContacts = () => {
    apiRequest<{ items: BeneficiaryItem[] }>("/contacts")
      .then((r) => setContacts(r.items))
      .catch(() => {});
  };
  useEffect(loadContacts, []);

  const saveBeneficiary = async (identifier: string) => {
    setErr(null);
    setContactMsg(null);
    try {
      await apiRequest("/contacts", {
        method: "POST",
        body: { identifier, is_favorite: true },
      });
      setContactMsg(`Saved ${identifier} to Trusted Contacts.`);
      loadContacts();
    } catch (e2) {
      setErr(e2 instanceof ApiError ? e2.message : "Could not save beneficiary.");
    }
  };

  const toggleFavorite = async (b: BeneficiaryItem) => {
    await apiRequest(`/contacts/${b.id}`, {
      method: "PATCH",
      body: { is_favorite: !b.is_favorite },
    });
    loadContacts();
  };

  const removeContact = async (bId: string) => {
    await apiRequest(`/contacts/${bId}`, { method: "DELETE" });
    loadContacts();
  };

  const searchRecipients = async (q: string) => {
    setQuery(q);
    if (q.trim().length < 2) {
      setSuggestions([]);
      return;
    }
    try {
      const res = await apiRequest<{
        items: Array<{ id: string; full_name: string; pay_handle?: string | null; masked_email?: string; masked_phone?: string }>;
      }>(
        `/users/lookup?q=${encodeURIComponent(q)}`
      );
      setSuggestions(res.items);
    } catch {
      setSuggestions([]);
    }
  };

  const executeTransfer = async (authOpts: { stepUpToken?: string; transactionPin?: string } = {}) => {
    if (!selectedWallet || loading) return;
    setErr(null);
    setContactMsg(null);
    setLoading(true);
    try {
      const minor = parseMajorToMinorStrict(amount, selectedWallet.currency);
      const rawTarget = recipientEmail.trim();
      const isUuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(rawTarget);
      const bodyPayload =
        isUuid
          ? { recipient_id: rawTarget }
          : rawTarget.includes("@") && rawTarget.includes(".") && !rawTarget.startsWith("@")
            ? { recipient_email: rawTarget }
            : { recipient_identifier: rawTarget };

      const res = await apiRequest<Record<string, unknown>>("/transfers", {
        method: "POST",
        idempotencyKey: idemKey,
        stepUpToken: authOpts.stepUpToken,
        transactionPin: authOpts.transactionPin,
        body: {
          ...bodyPayload,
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
    <AppLayout title="Send Money" subtitle="Instant P2P transfers by @handle, phone, email, or QR with duplicate-payment protection">
      <div className="grid-2" style={{ alignItems: "start" }}>
        <div className="card">
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 14 }}>
            <h3 style={{ margin: 0 }}>Transfer Funds</h3>
            <button type="button" className="btn btn-secondary" style={{ padding: "5px 10px", fontSize: 12 }} onClick={() => setScanOpen(true)}>
              <ScanLine size={14} /> Scan QR
            </button>
          </div>
          {err && <div className="alert alert-error">{err}</div>}
          {contactMsg && <div className="alert alert-success">{contactMsg}</div>}
          {contacts.length > 0 && (
            <div style={{ marginBottom: 14 }}>
              <div style={{ fontSize: 11.5, fontWeight: 700, color: "var(--text-muted)", marginBottom: 6, textTransform: "uppercase", letterSpacing: "0.06em" }}>
                Quick Pay Trusted Contacts
              </div>
              <div style={{ display: "flex", flexWrap: "wrap", gap: 6 }}>
                {contacts.map((c) => (
                  <button
                    key={c.id}
                    type="button"
                    className="btn btn-secondary"
                    style={{
                      padding: "6px 11px",
                      fontSize: 12,
                      borderColor: recipientEmail === c.email || (c.pay_handle && recipientEmail === `@${c.pay_handle}`) ? "var(--brand-primary)" : undefined,
                      background: recipientEmail === c.email || (c.pay_handle && recipientEmail === `@${c.pay_handle}`) ? "#eff6ff" : undefined,
                    }}
                    onClick={() => {
                      setRecipientEmail(c.email);
                      setVerifiedRecipientName(c.nickname || c.full_name);
                    }}
                  >
                    {c.is_favorite && <Star size={12} color="#f59e0b" fill="#f59e0b" />}
                    {c.nickname || c.full_name}
                    {c.pay_handle && <span className="mono" style={{ opacity: 0.7 }}>@{c.pay_handle}</span>}
                  </button>
                ))}
              </div>
            </div>
          )}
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
            <label className="field-label">Find Recipient (by @handle, phone, name, or email)</label>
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
                      setRecipientEmail(u.pay_handle ? `@${u.pay_handle}` : u.id);
                      setVerifiedRecipientName(u.full_name);
                      setSuggestions([]);
                    }}
                  >
                    {u.full_name}{" "}
                    {u.pay_handle
                      ? `(@${u.pay_handle})`
                      : `(${u.masked_email || u.masked_phone || u.id.slice(0, 8)})`}
                  </button>
                ))}
              </div>
            )}
          </div>

          <form
            onSubmit={(e) => {
              e.preventDefault();
              void executeTransfer();
            }}
            style={{ display: "flex", flexDirection: "column", gap: 12 }}
          >
            <div>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                <label className="field-label">Recipient (@handle, Phone, Email, or NXW Wallet Ref)</label>
                {verifiedRecipientName && (
                  <span style={{ fontSize: 11.5, color: "var(--color-success)", fontWeight: 600, display: "inline-flex", alignItems: "center", gap: 4 }}>
                    <CheckCircle2 size={12} /> Verified: {verifiedRecipientName}
                  </span>
                )}
              </div>
              <div style={{ display: "flex", gap: 8 }}>
                <input
                  className="input"
                  type="text"
                  required
                  placeholder="recipient@example.com"
                  value={recipientEmail}
                  onChange={(e) => {
                    setRecipientEmail(e.target.value);
                    setVerifiedRecipientName(null);
                  }}
                />
                {recipientEmail.trim().length >= 3 &&
                  !contacts.some(
                    (c) =>
                      c.email === recipientEmail.trim().toLowerCase() ||
                      (c.pay_handle && `@${c.pay_handle}` === recipientEmail.trim().toLowerCase())
                  ) && (
                    <button
                      type="button"
                      className="btn btn-secondary"
                      style={{ padding: "8px 11px", fontSize: 12 }}
                      onClick={() => void saveBeneficiary(recipientEmail.trim())}
                      title="Save to Trusted Contacts"
                    >
                      <BookmarkPlus size={14} /> Save
                    </button>
                  )}
              </div>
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
                <input
                  className="input tabular"
                  type="number"
                  step={stepForCurrency(selectedWallet?.currency || "INR")}
                  min={stepForCurrency(selectedWallet?.currency || "INR")}
                  required
                  value={amount}
                  onChange={(e) => setAmount(e.target.value)}
                />
                <div style={{ display: "flex", gap: 6, flexWrap: "wrap", marginTop: 6 }}>
                  {["250", "500", "1500", "5000"].map((p) => (
                    <button
                      key={p}
                      type="button"
                      className="btn btn-secondary"
                      style={{ padding: "3px 8px", fontSize: 11.5 }}
                      onClick={() => setAmount(p)}
                    >
                      +{p}
                    </button>
                  ))}
                </div>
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
                  <option value="FOOD_DINING">Food &amp; Dining</option>
                  <option value="UTILITIES">Utilities &amp; Rent</option>
                  <option value="TRAVEL">Travel</option>
                  <option value="OTHER">Other</option>
                </select>
              </div>
            </div>

            <div className="surface-inset" style={{ padding: 12 }}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 6 }}>
                <span style={{ fontSize: 11.5, color: "var(--text-muted)", fontWeight: 700 }}>DUPLICATE PROTECTION KEY</span>
                <button type="button" className="btn btn-secondary" style={{ padding: "3px 8px", fontSize: 11 }} onClick={() => setIdemKey(rotateIdempotencyKey("send-money"))}>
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
                <button type="button" className="btn btn-amber" onClick={() => void executeTransfer()}>
                  Test Duplicate Protection
                </button>
              )}
            </div>
          </form>
        </div>

        <div style={{ display: "flex", flexDirection: "column", gap: 20 }}>
          <div className="card">
            <h3 style={{ margin: "0 0 12px" }}>Saved Beneficiaries</h3>
            {contacts.length === 0 ? (
              <div className="surface-inset" style={{ padding: 14, color: "var(--text-muted)", fontSize: 13 }}>
                No saved beneficiaries yet. Enter any recipient `@handle`, phone, or email and click <strong>Save</strong> for 1-tap repeat transfers.
              </div>
            ) : (
              <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                {contacts.map((c) => (
                  <div key={c.id} className="surface-inset" style={{ padding: "10px 12px", display: "flex", justifyContent: "space-between", alignItems: "center", gap: 10 }}>
                    <div
                      style={{ cursor: "pointer", flex: 1 }}
                      onClick={() => {
                        setRecipientEmail(c.email);
                        setVerifiedRecipientName(c.nickname || c.full_name);
                      }}
                    >
                      <div style={{ fontWeight: 700, fontSize: 13 }}>
                        {c.nickname || c.full_name}{" "}
                        {c.pay_handle && <span className="mono" style={{ fontSize: 11.5, color: "var(--text-accent)" }}>@{c.pay_handle}</span>}
                      </div>
                      <div style={{ fontSize: 11.5, color: "var(--text-muted)" }}>{c.masked_email}</div>
                    </div>
                    <div style={{ display: "flex", gap: 6, alignItems: "center" }}>
                      <button
                        type="button"
                        className="btn btn-secondary"
                        style={{ padding: "5px 8px" }}
                        onClick={() => void toggleFavorite(c)}
                        title={c.is_favorite ? "Remove favorite" : "Star favorite"}
                      >
                        <Star size={13} color={c.is_favorite ? "#f59e0b" : "#64748b"} fill={c.is_favorite ? "#f59e0b" : "none"} />
                      </button>
                      <button
                        type="button"
                        className="btn btn-danger"
                        style={{ padding: "5px 8px" }}
                        onClick={() => void removeContact(c.id)}
                        title="Remove beneficiary"
                      >
                        <Trash2 size={13} />
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>

          <div className="card">
            <h3 style={{ margin: "0 0 12px" }}>Transfer Protection &amp; Speed</h3>
            <ul style={{ margin: 0, paddingLeft: 18, color: "var(--text-secondary)", lineHeight: 1.8, fontSize: 13.5 }}>
              <li><strong>Instant Multi-Currency Delivery</strong>: Funds arrive immediately—even opening the matching currency vault automatically for your recipient.</li>
              <li><strong>Duplicate Retry Shield</strong>: Network timeouts or accidental double-taps reuse your protection key so you are never charged twice.</li>
              <li><strong>PIN &amp; 2FA Verification</strong>: Enable Wallet PIN in Security or trigger step-up verification for high-value transfers.</li>
              <li><strong>Official Receipt</strong>: Every transfer issues an official PDF receipt and balanced ledger proof.</li>
            </ul>
          </div>
        </div>
      </div>

      <ScanQrModal open={scanOpen} onClose={() => setScanOpen(false)} />
      <StepUpModal
        open={stepUpOpen}
        reasonCodes={stepUpReasons}
        onClose={() => setStepUpOpen(false)}
        onVerified={(tok) => {
          setStepUpOpen(false);
          void executeTransfer({ stepUpToken: tok });
        }}
        onPinSubmitted={(pin) => {
          setStepUpOpen(false);
          void executeTransfer({ transactionPin: pin });
        }}
      />
    </AppLayout>
  );
};

export const RequestMoneyPage: React.FC = () => {
  const { user, refreshAll } = useAuth();
  const [items, setItems] = useState<PaymentRequestItem[]>([]);
  const [mode, setMode] = useState<"single" | "split">("single");
  const [payerEmail, setPayerEmail] = useState("");
  const [splitParticipants, setSplitParticipants] = useState<string[]>(["", ""]);
  const [currency, setCurrency] = useState("INR");
  const [amount, setAmount] = useState("500");
  const [description, setDescription] = useState("Shared dinner split");
  const [stepUpOpen, setStepUpOpen] = useState(false);
  const [stepUpReasons, setStepUpReasons] = useState<string[]>([]);
  const [pendingAcceptId, setPendingAcceptId] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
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
    if (submitting) return;
    setErr(null);
    setMsg(null);
    setSubmitting(true);
    try {
      const minor = parseMajorToMinorStrict(amount, currency);
      if (mode === "split") {
        const cleanParts = splitParticipants.map((p) => p.trim()).filter(Boolean);
        if (cleanParts.length < 1) {
          setErr("Enter at least one friend (@handle, phone, or email) to split with.");
          return;
        }
        const splitRes = await apiRequest<{ requests: PaymentRequestItem[] }>("/payment-requests/split", {
          method: "POST",
          idempotencyKey: loadOrCreateIdempotencyKey("bill-split-create"),
          body: {
            participants: cleanParts.map((identifier) => ({ identifier })),
            total_amount_minor: minor,
            currency,
            description,
          },
        });
        rotateIdempotencyKey("bill-split-create");
        setMsg(`Split request sent to ${splitRes.requests.length} people in ${currency}.`);
      } else {
        await apiRequest("/payment-requests", {
          method: "POST",
          idempotencyKey: loadOrCreateIdempotencyKey("pay-req-create"),
          body: { payer_identifier: payerEmail.trim(), amount_minor: minor, currency, description },
        });
        rotateIdempotencyKey("pay-req-create");
        setMsg("Payment request sent.");
      }
      load();
    } catch (e2) {
      setErr(e2 instanceof ApiError || e2 instanceof Error ? e2.message : "Failed to send request.");
    } finally {
      setSubmitting(false);
    }
  };

  const act = async (
    id: string,
    action: "accept" | "decline" | "cancel" | "remind",
    authOpts: { stepUpToken?: string; transactionPin?: string } = {}
  ) => {
    if (submitting) return;
    setErr(null);
    setMsg(null);
    setSubmitting(true);
    try {
      const storageScope =
        action === "accept"
          ? `pay-req-accept:${id}`
          : action === "decline"
            ? `pay-req-decline:${id}`
            : action === "cancel"
              ? `pay-req-cancel:${id}`
              : null;
      await apiRequest(`/payment-requests/${id}/${action}`, {
        method: "POST",
        idempotencyKey: storageScope ? loadOrCreateIdempotencyKey(storageScope) : undefined,
        stepUpToken: authOpts.stepUpToken,
        transactionPin: authOpts.transactionPin,
      });
      if (storageScope) rotateIdempotencyKey(storageScope);
      setMsg(action === "remind" ? "Reminder sent cleanly." : `Payment request ${action}ed.`);
      load();
      await refreshAll();
    } catch (e2) {
      if (e2 instanceof ApiError && e2.status === 428) {
        setPendingAcceptId(id);
        setStepUpReasons((e2.details?.reason_codes as string[]) || ["STEP_UP_REQUIRED"]);
        setStepUpOpen(true);
      } else {
        setErr(e2 instanceof ApiError ? e2.message : "Action failed.");
      }
    } finally {
      setSubmitting(false);
    }
  };

  const validParticipantCount = splitParticipants.filter((p) => p.trim()).length;

  return (
    <AppLayout title="Request Money & Split Bills" subtitle="Send multi-currency requests, split shared expenses, remind friends, or pay in 1 tap">
      {msg && <div className="alert alert-success">{msg}</div>}
      {err && <div className="alert alert-error">{err}</div>}
      <div className="grid-2" style={{ alignItems: "start" }}>
        <div className="card">
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 14, flexWrap: "wrap", gap: 8 }}>
            <h3 style={{ margin: 0 }}>{mode === "split" ? "Split a Bill" : "New Payment Request"}</h3>
            <div style={{ display: "flex", gap: 6 }}>
              <button
                type="button"
                className={`btn ${mode === "single" ? "btn-primary" : "btn-secondary"}`}
                style={{ padding: "5px 10px", fontSize: 12 }}
                onClick={() => setMode("single")}
              >
                Single
              </button>
              <button
                type="button"
                className={`btn ${mode === "split" ? "btn-primary" : "btn-secondary"}`}
                style={{ padding: "5px 10px", fontSize: 12 }}
                onClick={() => setMode("split")}
              >
                <Users size={13} /> Split Bill
              </button>
            </div>
          </div>

          <form onSubmit={createReq} style={{ display: "flex", flexDirection: "column", gap: 12 }}>
            {mode === "single" ? (
              <div>
                <label className="field-label">Payer (@handle, Phone, or Email)</label>
                <input
                  className="input"
                  type="text"
                  required
                  placeholder="@diya or payer@example.com"
                  value={payerEmail}
                  onChange={(e) => setPayerEmail(e.target.value)}
                />
              </div>
            ) : (
              <div>
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 6 }}>
                  <label className="field-label" style={{ marginBottom: 0 }}>Friends to Split With</label>
                  <button
                    type="button"
                    className="btn btn-secondary"
                    style={{ padding: "3px 8px", fontSize: 11.5 }}
                    onClick={() => setSplitParticipants((p) => [...p, ""])}
                  >
                    <Plus size={12} /> Add Friend
                  </button>
                </div>
                <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                  {splitParticipants.map((val, idx) => (
                    <div key={idx} style={{ display: "flex", gap: 6 }}>
                      <input
                        className="input"
                        placeholder={`Friend #${idx + 1} (@handle, phone, or email)`}
                        value={val}
                        onChange={(e) => {
                          const next = [...splitParticipants];
                          next[idx] = e.target.value;
                          setSplitParticipants(next);
                        }}
                      />
                      {splitParticipants.length > 1 && (
                        <button
                          type="button"
                          className="btn btn-secondary"
                          style={{ padding: "6px 9px" }}
                          onClick={() => setSplitParticipants((p) => p.filter((_, i) => i !== idx))}
                        >
                          <Trash2 size={13} />
                        </button>
                      )}
                    </div>
                  ))}
                </div>
              </div>
            )}

            <div className="grid-2">
              <div>
                <label className="field-label">Currency</label>
                <select className="select" value={currency} onChange={(e) => setCurrency(e.target.value)}>
                  {CURRENCY_CODES.map((c) => (
                    <option key={c} value={c}>{c}</option>
                  ))}
                </select>
              </div>
              <div>
                <label className="field-label">{mode === "split" ? `Total Bill (${currency})` : `Amount (${currency})`}</label>
                <input
                  className="input tabular"
                  type="number"
                  step={stepForCurrency(currency)}
                  min={stepForCurrency(currency)}
                  required
                  value={amount}
                  onChange={(e) => setAmount(e.target.value)}
                />
              </div>
            </div>
            {mode === "split" && validParticipantCount > 0 && Number(amount) > 0 && (
              <div className="surface-inset" style={{ padding: "8px 12px", fontSize: 12.5, color: "var(--text-secondary)" }}>
                Each friend is requested ~<strong>{currency} {(Number(amount) / validParticipantCount).toFixed(2)}</strong> ({validParticipantCount} shares)
              </div>
            )}
            <div>
              <label className="field-label">Description</label>
              <input className="input" value={description} onChange={(e) => setDescription(e.target.value)} />
            </div>
            <button className="btn btn-primary" type="submit" disabled={submitting}>
              {submitting ? "Sending..." : mode === "split" ? "Send Split Requests" : "Send Request"}
            </button>
          </form>
        </div>

        <div className="card">
          <h3 style={{ margin: "0 0 12px" }}>Incoming &amp; Outgoing Requests</h3>
          <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
            {items.length === 0 ? (
              <div style={{ color: "var(--text-muted)" }}>No payment requests yet.</div>
            ) : (
              items.map((pr) => {
                const isPayer = pr.payer_user_id === user?.id;
                return (
                  <div key={pr.id} className="surface-inset" style={{ padding: 12 }}>
                    <div style={{ display: "flex", justifyContent: "space-between", marginBottom: 6, gap: 8, flexWrap: "wrap" }}>
                      <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                        <span className="mono" style={{ fontSize: 12, color: "var(--text-accent)", fontWeight: 600 }}>{pr.reference}</span>
                        {pr.split_group_id && <span className="badge badge-info" style={{ fontSize: 10, padding: "1px 6px" }}>SPLIT</span>}
                      </div>
                      <StatusBadge status={pr.status} />
                    </div>
                    <div style={{ fontWeight: 700, fontSize: 16 }} className="tabular">{pr.amount_formatted}</div>
                    <div style={{ fontSize: 12.5, color: "var(--text-secondary)", marginBottom: 8 }}>
                      {isPayer
                        ? `From ${pr.requester_name}${pr.requester_handle ? ` (@${pr.requester_handle})` : ""}`
                        : `To ${pr.payer_name}${pr.payer_handle ? ` (@${pr.payer_handle})` : ""}`}{" "}
                      · {pr.description}
                    </div>
                    {pr.status === "PENDING" && (
                      <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                        {isPayer ? (
                          <>
                            <button className="btn btn-primary" disabled={submitting} style={{ padding: "5px 12px", fontSize: 12 }} onClick={() => void act(pr.id, "accept")}>
                              Accept &amp; Pay
                            </button>
                            <button className="btn btn-danger" disabled={submitting} style={{ padding: "5px 12px", fontSize: 12 }} onClick={() => void act(pr.id, "decline")}>
                              Decline
                            </button>
                          </>
                        ) : (
                          <>
                            <button className="btn btn-secondary" disabled={submitting} style={{ padding: "5px 12px", fontSize: 12 }} onClick={() => void act(pr.id, "remind")}>
                              Remind
                            </button>
                            <button className="btn btn-secondary" disabled={submitting} style={{ padding: "5px 12px", fontSize: 12 }} onClick={() => void act(pr.id, "cancel")}>
                              Cancel
                            </button>
                          </>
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

      <StepUpModal
        open={stepUpOpen}
        reasonCodes={stepUpReasons}
        onClose={() => setStepUpOpen(false)}
        onVerified={(tok) => {
          setStepUpOpen(false);
          if (pendingAcceptId) void act(pendingAcceptId, "accept", { stepUpToken: tok });
        }}
        onPinSubmitted={(pin) => {
          setStepUpOpen(false);
          if (pendingAcceptId) void act(pendingAcceptId, "accept", { transactionPin: pin });
        }}
      />
    </AppLayout>
  );
};

export const WithdrawPage: React.FC = () => {
  const { wallets, refreshAll, realtimeVersion } = useAuth();
  const [walletId, setWalletId] = useState("");
  const [methods, setMethods] = useState<PaymentMethod[]>([]);
  const [selectedMethodId, setSelectedMethodId] = useState("");
  const [amount, setAmount] = useState("1000");
  const [simMode, setSimMode] = useState("SUCCESS");
  const [idemKey, setIdemKey] = useState(() => loadOrCreateIdempotencyKey("withdraw"));
  const [result, setResult] = useState<Record<string, unknown> | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [stepUpOpen, setStepUpOpen] = useState(false);
  const [stepUpReasons, setStepUpReasons] = useState<string[]>([]);
  const [syncing, setSyncing] = useState(false);
  const [loading, setLoading] = useState(false);
  const selectedWallet = wallets.find((w) => w.id === walletId) || wallets[0];

  useEffect(() => {
    apiRequest<{ items: PaymentMethod[] }>("/funding/payment-methods")
      .then((r) => {
        const banks = r.items.filter((m) => m.method_type === "BANK_ACCOUNT");
        const list = banks.length > 0 ? banks : r.items;
        setMethods(list);
        if (list[0]) {
          const def = list.find((m) => m.is_default) || list[0];
          setSelectedMethodId(def.id);
        }
      })
      .catch(() => {});
  }, []);

  useEffect(() => {
    const txId = result?.transaction_id ? String(result.transaction_id) : "";
    const curStatus = String(result?.status || "").toUpperCase();
    if (!txId || !["PENDING", "PROCESSING"].includes(curStatus)) return;
    apiRequest<Record<string, unknown>>(`/transactions/${txId}`)
      .then((detail) => {
        setResult((prev) =>
          prev
            ? {
                ...prev,
                status: detail.status,
                hold_status:
                  detail.status === "SUCCEEDED"
                    ? "CAPTURED"
                    : detail.status === "FAILED"
                      ? "RELEASED"
                      : prev.hold_status,
              }
            : prev
        );
      })
      .catch(() => {});
  }, [realtimeVersion]);

  const submitWithdrawal = async (authOpts: { stepUpToken?: string; transactionPin?: string } = {}) => {
    if (!selectedWallet || loading) return;
    setErr(null);
    setResult(null);
    setLoading(true);
    try {
      const minor = parseMajorToMinorStrict(amount, selectedWallet.currency);
      const res = await apiRequest<Record<string, unknown>>("/withdrawals", {
        method: "POST",
        idempotencyKey: idemKey,
        stepUpToken: authOpts.stepUpToken,
        transactionPin: authOpts.transactionPin,
        body: {
          wallet_id: selectedWallet.id,
          payment_method_id: selectedMethodId || undefined,
          amount_minor: minor,
          currency: selectedWallet.currency,
          sim_mode: simMode,
        },
      });
      setResult(res);
      await refreshAll();
    } catch (e2) {
      if (e2 instanceof ApiError && e2.status === 428) {
        setStepUpReasons((e2.details?.reason_codes as string[]) || ["STEP_UP_REQUIRED"]);
        setStepUpOpen(true);
      } else {
        setErr(e2 instanceof ApiError || e2 instanceof Error ? e2.message : "Withdrawal failed.");
      }
    } finally {
      setLoading(false);
    }
  };

  const syncWithdrawalStatus = async () => {
    const txId = result?.transaction_id ? String(result.transaction_id) : "";
    if (!txId) return;
    setSyncing(true);
    try {
      const detail = await apiRequest<Record<string, unknown>>(`/transactions/${txId}/sync-status`, { method: "POST" });
      setResult((prev) =>
        prev
          ? {
              ...prev,
              status: detail.status,
              hold_status:
                detail.status === "SUCCEEDED"
                  ? "CAPTURED"
                  : detail.status === "FAILED"
                    ? "RELEASED"
                    : prev.hold_status,
            }
          : prev
      );
      await refreshAll();
    } catch (e2) {
      setErr(e2 instanceof ApiError ? e2.message : "Status sync failed.");
    } finally {
      setSyncing(false);
    }
  };

  return (
    <AppLayout title="Withdraw to Bank" subtitle="Simulate bank payout settlement via held-balance reservation (virtual demo funds)">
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
                {(st === "UNKNOWN" || st === "PENDING" || st === "PROCESSING") && (
                  <div style={{ fontSize: 12, marginTop: 6, display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                    <span>Hold remains active until bank confirmation or automated reconciliation confirms final state.</span>
                    <button type="button" className="btn btn-secondary" style={{ padding: "4px 9px", fontSize: 11.5 }} disabled={syncing} onClick={syncWithdrawalStatus}>
                      <RefreshCw size={12} /> {syncing ? "Checking..." : "Check Bank Status"}
                    </button>
                  </div>
                )}
              </div>
            );
          })()}
          <form
            onSubmit={(e) => {
              e.preventDefault();
              void submitWithdrawal();
            }}
            style={{ display: "flex", flexDirection: "column", gap: 12 }}
          >
            <div>
              <label className="field-label">Source Wallet</label>
              <select
                className="select"
                value={selectedWallet?.id || ""}
                onChange={(e) => {
                  setWalletId(e.target.value);
                  if (result) { setIdemKey(rotateIdempotencyKey("withdraw")); setResult(null); }
                }}
              >
                {wallets.map((w) => (
                  <option key={w.id} value={w.id}>
                    {w.currency} · {w.label} (Avail: {w.available_formatted}, Held: {w.held_formatted})
                  </option>
                ))}
              </select>
            </div>
            {methods.length > 0 && (
              <div>
                <label className="field-label">Destination Bank Account</label>
                <select className="select" value={selectedMethodId} onChange={(e) => setSelectedMethodId(e.target.value)}>
                  {methods.map((m) => (
                    <option key={m.id} value={m.id}>
                      {m.label} · {m.masked_identifier}{m.is_default ? " (Default)" : ""}
                    </option>
                  ))}
                </select>
              </div>
            )}
            <div>
              <label className="field-label">Amount ({selectedWallet?.currency || "INR"})</label>
              <input
                className="input tabular"
                type="number"
                step={stepForCurrency(selectedWallet?.currency || "INR")}
                min={stepForCurrency(selectedWallet?.currency || "INR")}
                required
                value={amount}
                onChange={(e) => {
                  setAmount(e.target.value);
                  if (result) { setIdemKey(rotateIdempotencyKey("withdraw")); setResult(null); }
                }}
              />
              <div style={{ display: "flex", gap: 6, flexWrap: "wrap", marginTop: 8 }}>
                {["500", "1000", "2500", "5000"].map((p) => (
                  <button
                    key={p}
                    type="button"
                    className="btn btn-secondary"
                    style={{ padding: "4px 10px", fontSize: 12 }}
                    onClick={() => {
                      setAmount(p);
                      if (result) { setIdemKey(rotateIdempotencyKey("withdraw")); setResult(null); }
                    }}
                  >
                    {p}
                  </button>
                ))}
              </div>
            </div>
            <details className="surface-inset" style={{ padding: "10px 12px" }}>
              <summary style={{ cursor: "pointer", fontSize: 12, fontWeight: 600, color: "var(--text-secondary)" }}>
                Payout Gateway Simulation Controls (QA)
              </summary>
              <div style={{ marginTop: 10 }}>
                <label className="field-label">Payout Settlement Mode</label>
                <select className="select" value={simMode} onChange={(e) => setSimMode(e.target.value)}>
                  <option value="SUCCESS">Instant Bank Confirmation</option>
                  <option value="FAIL">Bank Decline (Auto-Release Hold)</option>
                  <option value="DELAYED">Delayed Clearing (Hold Active 1.5s)</option>
                  <option value="TIMEOUT">Gateway Timeout (Pending Reconciliation)</option>
                </select>
              </div>
            </details>
            <div style={{ display: "flex", gap: 8 }}>
              <button className="btn btn-primary" type="submit" disabled={loading} style={{ flex: 1 }}>
                {loading ? "Processing Payout..." : "Withdraw to Bank"}
              </button>
              <button
                type="button"
                className="btn btn-secondary"
                onClick={() => {
                  setIdemKey(rotateIdempotencyKey("withdraw"));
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

      <StepUpModal
        open={stepUpOpen}
        reasonCodes={stepUpReasons}
        onClose={() => setStepUpOpen(false)}
        onVerified={(tok) => {
          setStepUpOpen(false);
          void submitWithdrawal({ stepUpToken: tok });
        }}
        onPinSubmitted={(pin) => {
          setStepUpOpen(false);
          void submitWithdrawal({ transactionPin: pin });
        }}
      />
    </AppLayout>
  );
};

export const MerchantsPage: React.FC = () => {
  const { wallets, refreshAll } = useAuth();
  const [searchParams] = useSearchParams();
  const [merchants, setMerchants] = useState<MerchantItem[]>([]);
  const [selectedMerchantId, setSelectedMerchantId] = useState("");
  const [sourceWalletId, setSourceWalletId] = useState("");
  const [payAmount, setPayAmount] = useState(() => searchParams.get("am") || "500");
  const [linkRef, setLinkRef] = useState(searchParams.get("pay") || "");
  const [resolvedLink, setResolvedLink] = useState<MerchantPaymentLinkLookup | null>(null);
  const [bizName, setBizName] = useState("");
  const [bizCurrency, setBizCurrency] = useState("INR");
  const [qrAmount, setQrAmount] = useState("750");
  const [createdQr, setCreatedQr] = useState<{ reference: string; qr_payload: string } | null>(null);
  const [settlements, setSettlements] = useState<MerchantSettlementItem[]>([]);
  const [stepUpOpen, setStepUpOpen] = useState(false);
  const [scanOpen, setScanOpen] = useState(false);
  const [stepUpReasons, setStepUpReasons] = useState<string[]>([]);
  const [submittingPay, setSubmittingPay] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);

  const load = () => {
    apiRequest<{ items: MerchantItem[] }>("/merchants")
      .then((r) => {
        setMerchants(r.items);
        const mcParam = searchParams.get("mc")?.trim().toUpperCase();
        if (mcParam) {
          const matched = r.items.find((m) => m.merchant_code === mcParam);
          if (matched) setSelectedMerchantId(matched.id);
        } else if (!selectedMerchantId && r.items[0]) {
          setSelectedMerchantId(r.items[0].id);
        }
        const mine = r.items.find((m) => m.is_mine);
        if (mine) {
          apiRequest<{ items: MerchantSettlementItem[] }>(`/merchants/${mine.id}/settlements`)
            .then((s) => setSettlements(s.items))
            .catch(() => {});
        }
      })
      .catch(() => {});
  };
  useEffect(load, []);

  useEffect(() => {
    const clean = linkRef.trim().toUpperCase();
    if (!clean.startsWith("MPL-")) {
      setResolvedLink(null);
      return;
    }
    apiRequest<MerchantPaymentLinkLookup>(`/merchants/payment-links/${encodeURIComponent(clean)}`)
      .then(setResolvedLink)
      .catch(() => setResolvedLink(null));
  }, [linkRef]);

  const activeMerchant = merchants.find((m) => m.id === selectedMerchantId);
  const payCurrency = resolvedLink?.currency || activeMerchant?.currency || searchParams.get("cu") || "INR";
  const matchingWallets = wallets.filter((w) => w.currency === payCurrency);
  const selectedPayerWallet = matchingWallets.find((w) => w.id === sourceWalletId) || matchingWallets[0];

  const payMerchant = async (authOpts: { stepUpToken?: string; transactionPin?: string } = {}) => {
    if (submittingPay) return;
    setErr(null);
    setMsg(null);
    setSubmittingPay(true);
    try {
      const body = linkRef.trim()
        ? {
            payment_link_reference: linkRef.trim(),
            source_wallet_id: selectedPayerWallet?.id || undefined,
          }
        : {
            merchant_id: selectedMerchantId,
            source_wallet_id: selectedPayerWallet?.id || undefined,
            amount_minor: parseMajorToMinorStrict(payAmount, payCurrency),
            currency: payCurrency,
          };
      const merchKey = loadOrCreateIdempotencyKey("merchant-pay");
      const res = await apiRequest<Record<string, unknown>>("/merchant-payments", {
        method: "POST",
        idempotencyKey: merchKey,
        stepUpToken: authOpts.stepUpToken,
        transactionPin: authOpts.transactionPin,
        body,
      });
      rotateIdempotencyKey("merchant-pay");
      setMsg(`Paid ${String(res.amount_formatted)} to ${String(res.business_name)} (${String(res.reference)})`);
      load();
      await refreshAll();
    } catch (e2) {
      if (e2 instanceof ApiError && e2.status === 428) {
        setStepUpReasons((e2.details?.reason_codes as string[]) || ["STEP_UP_REQUIRED"]);
        setStepUpOpen(true);
      } else {
        setErr(e2 instanceof ApiError || e2 instanceof Error ? e2.message : "Merchant payment failed.");
      }
    } finally {
      setSubmittingPay(false);
    }
  };

  const registerMerchant = async (e: React.FormEvent) => {
    e.preventDefault();
    setErr(null);
    try {
      await apiRequest("/merchants", {
        method: "POST",
        body: { business_name: bizName, category: "MERCHANT_RETAIL", currency: bizCurrency },
      });
      setBizName("");
      setMsg("Merchant storefront and dedicated merchant wallet created.");
      load();
      await refreshAll();
    } catch (e2) {
      setErr(e2 instanceof ApiError ? e2.message : "Registration failed.");
    }
  };

  const generateQrLink = async (merchantId: string, merchCurr: string) => {
    try {
      const minor = parseMajorToMinorStrict(qrAmount, merchCurr);
      const res = await apiRequest<{ reference: string; qr_payload: string }>(
        `/merchants/${merchantId}/payment-links`,
        {
          method: "POST",
          body: { amount_minor: minor, currency: merchCurr, description: "QR Checkout" },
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
      const settleKey = loadOrCreateIdempotencyKey(`merchant-settle:${merchantId}`);
      const res = await apiRequest<Record<string, unknown>>(`/merchants/${merchantId}/settlements`, {
        method: "POST",
        idempotencyKey: settleKey,
        body: { amount_minor: availMinor },
      });
      rotateIdempotencyKey(`merchant-settle:${merchantId}`);
      setMsg(`Settled ${String(res.amount_formatted)} to bank clearing ref ${String(res.bank_reference)}`);
      load();
    } catch (e2) {
      setErr(e2 instanceof ApiError ? e2.message : "Settlement failed.");
    }
  };

  const myStore = merchants.find((m) => m.is_mine);

  return (
    <AppLayout title="Merchant Payments & Storefront Portal" subtitle="Pay merchants, scan or generate store QR links, and settle merchant balances">
      {msg && <div className="alert alert-success">{msg}</div>}
      {err && <div className="alert alert-error">{err}</div>}
      <div className="grid-2" style={{ marginBottom: 22, alignItems: "start" }}>
        <div className="card">
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 14 }}>
            <h3 style={{ margin: 0 }}>Pay a Merchant</h3>
            <button type="button" className="btn btn-secondary" style={{ padding: "5px 10px", fontSize: 12 }} onClick={() => setScanOpen(true)}>
              <ScanLine size={14} /> Scan QR
            </button>
          </div>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              void payMerchant();
            }}
            style={{ display: "flex", flexDirection: "column", gap: 12 }}
          >
            <div>
              <label className="field-label">Select Registered Merchant</label>
              <select className="select" value={selectedMerchantId} onChange={(e) => setSelectedMerchantId(e.target.value)}>
                {merchants.map((m) => (
                  <option key={m.id} value={m.id}>
                    {m.business_name} ({m.merchant_code} · {m.currency || "INR"})
                  </option>
                ))}
              </select>
            </div>
            {matchingWallets.length === 0 ? (
              <div className="alert alert-warning" style={{ marginBottom: 0 }}>
                Merchant accepts <strong>{payCurrency}</strong>. Open or convert funds in{" "}
                <Link to="/exchange" style={{ textDecoration: "underline", fontWeight: 700 }}>Currency Exchange</Link> to pay in {payCurrency}.
              </div>
            ) : (
              <div>
                <label className="field-label">Pay From ({payCurrency} Wallet)</label>
                <select className="select" value={selectedPayerWallet?.id || ""} onChange={(e) => setSourceWalletId(e.target.value)}>
                  {matchingWallets.map((w) => (
                    <option key={w.id} value={w.id}>
                      {w.currency} · {w.label} ({w.available_formatted})
                    </option>
                  ))}
                </select>
              </div>
            )}
            <div>
              <label className="field-label">Amount ({payCurrency})</label>
              <input
                className="input tabular"
                type="number"
                step={stepForCurrency(payCurrency)}
                min={stepForCurrency(payCurrency)}
                value={payAmount}
                onChange={(e) => setPayAmount(e.target.value)}
              />
            </div>
            <div>
              <label className="field-label">Or Pay via QR Payment Link Reference</label>
              <input className="input mono" placeholder="Optional MPL-... code" value={linkRef} onChange={(e) => setLinkRef(e.target.value)} />
            </div>
            {resolvedLink && (
              <div className="surface-inset" style={{ padding: 12, borderColor: "var(--border-accent)", background: "#eff6ff" }}>
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 4 }}>
                  <strong style={{ fontSize: 13 }}>{resolvedLink.business_name}</strong>
                  <StatusBadge status={resolvedLink.status} />
                </div>
                <div style={{ fontSize: 12, color: "var(--text-secondary)" }}>
                  {resolvedLink.description || "QR Payment Checkout"} ·{" "}
                  <strong>{resolvedLink.amount_formatted || "Custom amount"}</strong> ({resolvedLink.currency})
                </div>
              </div>
            )}
            <button className="btn btn-primary" type="submit" disabled={matchingWallets.length === 0 || submittingPay}>
              {submittingPay ? "Processing..." : "Pay Merchant Now"}
            </button>
          </form>
        </div>

        <div className="card">
          <h3 style={{ margin: "0 0 14px" }}>Register Merchant Storefront</h3>
          <form onSubmit={registerMerchant} style={{ display: "flex", gap: 8, marginBottom: 18, flexWrap: "wrap" }}>
            <input className="input" style={{ flex: "1 1 180px" }} required placeholder="Business Name (e.g. NexaPay Cafe)" value={bizName} onChange={(e) => setBizName(e.target.value)} />
            <select className="select" style={{ width: 92 }} value={bizCurrency} onChange={(e) => setBizCurrency(e.target.value)}>
              {CURRENCY_CODES.map((c) => (
                <option key={c} value={c}>{c}</option>
              ))}
            </select>
            <button className="btn btn-secondary" type="submit">Onboard</button>
          </form>

          {createdQr ? (
            <div className="surface-inset" style={{ padding: 16, display: "flex", gap: 16, alignItems: "center", flexWrap: "wrap" }}>
              <QrCodeBox
                value={`${window.location.origin}/merchants?pay=${createdQr.reference}`}
                size={150}
                caption={createdQr.reference}
                allowDownload
                downloadName={`${createdQr.reference}.png`}
              />
              <div style={{ flex: 1, minWidth: 180 }}>
                <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 6 }}>
                  <QrCode size={17} color="#1d4ed8" />
                  <strong>Scannable QR Checkout Ready</strong>
                </div>
                <div className="mono" style={{ fontSize: 11.5, color: "var(--text-secondary)", wordBreak: "break-all", marginBottom: 10 }}>
                  {createdQr.qr_payload}
                </div>
                <button
                  type="button"
                  className="btn btn-secondary"
                  style={{ fontSize: 12, padding: "6px 10px" }}
                  onClick={() => {
                    void navigator.clipboard?.writeText(`${window.location.origin}/merchants?pay=${createdQr.reference}`);
                    setMsg(`Copied checkout link for ${createdQr.reference}.`);
                  }}
                >
                  <Copy size={13} /> Copy Checkout URL
                </button>
              </div>
            </div>
          ) : myStore?.static_qr_payload ? (
            <div className="surface-inset" style={{ padding: 14, display: "flex", gap: 14, alignItems: "center", flexWrap: "wrap" }}>
              <QrCodeBox
                value={myStore.static_qr_payload}
                size={128}
                caption={`Store Counter QR (${myStore.merchant_code})`}
                allowDownload
                downloadName={`${myStore.merchant_code}.png`}
              />
              <div style={{ flex: 1, minWidth: 160 }}>
                <div style={{ fontWeight: 700, fontSize: 13.5, marginBottom: 4 }}>{myStore.business_name}</div>
                <div style={{ fontSize: 12, color: "var(--text-secondary)" }}>
                  Accept counter payments continuously using this static storefront QR or generate single-use amount-locked QR invoices below.
                </div>
              </div>
            </div>
          ) : (
            <div className="surface-inset" style={{ padding: 14, fontSize: 12.5, color: "var(--text-muted)" }}>
              Tip: Try sample seeded QR checkout reference <code className="mono">MPL-NEXORACAFE</code> in the box on the left to preview a verified store invoice.
            </div>
          )}
        </div>
      </div>

      {settlements.length > 0 && (
        <div className="card" style={{ marginBottom: 22 }}>
          <h3 style={{ margin: "0 0 12px" }}>My Store Settlement History</h3>
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>Bank Settlement Ref</th>
                  <th>Status</th>
                  <th style={{ textAlign: "right" }}>Settled Amount</th>
                  <th>Settled At</th>
                </tr>
              </thead>
              <tbody>
                {settlements.map((s) => (
                  <tr key={s.id}>
                    <td className="mono" style={{ color: "var(--text-accent)", fontWeight: 600 }}>{s.bank_reference}</td>
                    <td><StatusBadge status={s.status} /></td>
                    <td className="tabular" style={{ textAlign: "right", fontWeight: 700 }}>{s.amount_formatted}</td>
                    <td style={{ fontSize: 12, color: "var(--text-muted)" }}>{new Date(s.created_at).toLocaleString()}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      <div className="card">
        <h3 style={{ margin: "0 0 12px" }}>Merchant Directory &amp; Settlement Dashboard</h3>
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
              {merchants.map((m) => {
                const mCurr = m.currency || "INR";
                return (
                  <tr key={m.id}>
                    <td className="mono" style={{ color: "var(--text-accent)", fontWeight: 600 }}>{m.merchant_code}</td>
                    <td style={{ fontWeight: 600 }}>{m.business_name} <span className="badge badge-neutral">{mCurr}</span></td>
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
                            title={`QR Link ${mCurr} Amount`}
                          />
                          <button className="btn btn-secondary" style={{ padding: "5px 10px", fontSize: 12 }} onClick={() => void generateQrLink(m.id, mCurr)}>
                            <Copy size={13} /> Gen QR
                          </button>
                          {m.wallet && m.wallet.available_balance_minor > 0 && (
                            <button
                              className="btn btn-primary"
                              style={{ padding: "5px 10px", fontSize: 12 }}
                              onClick={() => void settleMerchant(m.id, m.wallet!.available_balance_minor)}
                            >
                              Settle Bank
                            </button>
                          )}
                        </div>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </div>

      <ScanQrModal open={scanOpen} onClose={() => setScanOpen(false)} />
      <StepUpModal
        open={stepUpOpen}
        reasonCodes={stepUpReasons}
        onClose={() => setStepUpOpen(false)}
        onVerified={(tok) => {
          setStepUpOpen(false);
          void payMerchant({ stepUpToken: tok });
        }}
        onPinSubmitted={(pin) => {
          setStepUpOpen(false);
          void payMerchant({ transactionPin: pin });
        }}
      />
    </AppLayout>
  );
};
