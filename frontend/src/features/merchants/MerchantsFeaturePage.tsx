import React, { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { Copy, Download, KeyRound, QrCode, ScanLine } from "lucide-react";
import { AppLayout } from "../../components/Layout";
import { QrCodeBox } from "../../components/QrCodeBox";
import { ScanQrModal } from "../../components/ScanQrModal";
import { parseMajorToMinorStrict, StatusBadge } from "../../components/StatusBadge";
import { StepUpModal } from "../../components/StepUpModal";
import { useAuth } from "../../context/AuthContext";
import { apiRequest, ApiError, downloadProtectedFile } from "../../services/api";
import { CURRENCY_CODES, stepForCurrency } from "../../utils/currency";
import { loadOrCreateIdempotencyKey, rotateIdempotencyKey } from "../../utils/idempotency";
import type {
  MerchantItem,
  MerchantPaymentLinkLookup,
  MerchantSettlementItem,
  PaymentIntentItem,
} from "../../types";


export const MerchantsPage: React.FC = () => {
  const { wallets, refreshAll, realtimeVersion } = useAuth();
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
  const [paymentIntents, setPaymentIntents] = useState<PaymentIntentItem[]>([]);
  const [intentAmount, setIntentAmount] = useState("450");
  const [intentOrderRef, setIntentOrderRef] = useState("");
  const [revealedSecret, setRevealedSecret] = useState<{ merchantCode: string; version: number; secret: string } | null>(null);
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
    apiRequest<{ items: PaymentIntentItem[] }>("/payment-intents?limit=25")
      .then((r) => setPaymentIntents(r.items))
      .catch(() => {});
  };
  useEffect(load, [realtimeVersion]);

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

  const rotateWebhookSecret = async (m: MerchantItem) => {
    setErr(null);
    setMsg(null);
    try {
      const res = await apiRequest<{ webhook_key_version: number; webhook_secret: string }>(
        `/merchants/${m.id}/webhook-secret/rotate`,
        { method: "POST" }
      );
      setRevealedSecret({ merchantCode: m.merchant_code, version: res.webhook_key_version, secret: res.webhook_secret });
      setMsg(`Rotated webhook signing secret for ${m.business_name} to v${res.webhook_key_version}.`);
      load();
    } catch (e2) {
      setErr(e2 instanceof ApiError ? e2.message : "Could not rotate webhook secret.");
    }
  };

  const createIntent = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!myStore) return;
    setErr(null);
    setMsg(null);
    try {
      const mCurr = myStore.currency || "INR";
      const minor = parseMajorToMinorStrict(intentAmount, mCurr);
      const res = await apiRequest<PaymentIntentItem>("/payment-intents", {
        method: "POST",
        idempotencyKey: `pi-create-${Date.now()}`,
        body: {
          merchant_id: myStore.id,
          amount_minor: minor,
          currency: mCurr,
          order_reference: intentOrderRef.trim() || undefined,
        },
      });
      setIntentOrderRef("");
      setMsg(`Created two-step payment intent ${res.reference} (${res.amount_formatted}).`);
      load();
    } catch (e2) {
      setErr(e2 instanceof ApiError || e2 instanceof Error ? e2.message : "Failed to create payment intent.");
    }
  };

  const actPaymentIntent = async (intentId: string, action: "authorize" | "capture" | "cancel") => {
    setErr(null);
    setMsg(null);
    try {
      const res = await apiRequest<PaymentIntentItem>(`/payment-intents/${intentId}/${action}`, {
        method: "POST",
        idempotencyKey: `pi-${action}-${intentId}-${Date.now()}`,
        body: action === "authorize" ? { source_wallet_id: selectedPayerWallet?.id || undefined } : undefined,
      });
      setMsg(`Payment intent ${res.reference} transitioned to ${res.status}.`);
      load();
      await refreshAll();
    } catch (e2) {
      setErr(e2 instanceof ApiError ? e2.message : `Failed to ${action} payment intent.`);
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
              <div className="surface-inset" style={{ padding: 12, borderColor: "var(--border-accent)", background: "#f5f3ff" }}>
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
                  <QrCode size={17} color="#6d28d9" />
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

      {revealedSecret && (
        <div className="alert alert-info" style={{ marginBottom: 18 }}>
          <strong>Webhook Signing Key ({revealedSecret.merchantCode} · v{revealedSecret.version}) — Copy Now:</strong>{" "}
          <code className="mono">{revealedSecret.secret}</code>
        </div>
      )}

      {myStore && (
        <div className="card" style={{ marginBottom: 22 }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 10, marginBottom: 12 }}>
            <div>
              <h3 style={{ margin: 0 }}>Two-Step Payment Intents (Authorize &amp; Capture)</h3>
              <div style={{ fontSize: 12.5, color: "var(--text-muted)" }}>
                Reserve customer funds into held balance first, then capture net of versioned platform fee or cancel to release.
              </div>
            </div>
            <form onSubmit={createIntent} style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
              <input
                className="input tabular"
                style={{ width: 110 }}
                value={intentAmount}
                onChange={(e) => setIntentAmount(e.target.value)}
                placeholder="Amount"
              />
              <input
                className="input"
                style={{ width: 160 }}
                value={intentOrderRef}
                onChange={(e) => setIntentOrderRef(e.target.value)}
                placeholder="Order Ref (optional)"
              />
              <button className="btn btn-primary" type="submit">Create Intent</button>
            </form>
          </div>
          {paymentIntents.length > 0 && (
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr><th>Intent Ref</th><th>Merchant</th><th>Amount</th><th>Platform Fee</th><th>Status</th><th>Actions</th></tr>
                </thead>
                <tbody>
                  {paymentIntents.map((pi) => {
                    const isMine = pi.merchant_id === myStore?.id;
                    return (
                      <tr key={pi.id}>
                        <td className="mono" style={{ color: "var(--text-accent)", fontWeight: 600 }}>{pi.reference}</td>
                        <td>{pi.business_name || pi.merchant_code}</td>
                        <td className="tabular">{pi.amount_formatted}</td>
                        <td className="tabular">{pi.fee_formatted}</td>
                        <td><StatusBadge status={pi.status} /></td>
                        <td>
                          <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                            {pi.status === "CREATED" && !isMine && (
                              <button className="btn btn-primary" style={{ padding: "4px 9px", fontSize: 11.5 }} onClick={() => void actPaymentIntent(pi.id, "authorize")}>
                                Authorize Hold
                              </button>
                            )}
                            {pi.status === "AUTHORIZED" && isMine && (
                              <button className="btn btn-primary" style={{ padding: "4px 9px", fontSize: 11.5 }} onClick={() => void actPaymentIntent(pi.id, "capture")}>
                                Capture
                              </button>
                            )}
                            {["CREATED", "AUTHORIZED"].includes(pi.status) && (
                              <button className="btn btn-secondary" style={{ padding: "4px 9px", fontSize: 11.5 }} onClick={() => void actPaymentIntent(pi.id, "cancel")}>
                                Cancel / Release
                              </button>
                            )}
                          </div>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}

      {settlements.length > 0 && myStore && (
        <div className="card" style={{ marginBottom: 22 }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 10, marginBottom: 12 }}>
            <h3 style={{ margin: 0 }}>My Store Settlement History</h3>
            <div style={{ display: "flex", gap: 8 }}>
              <button
                className="btn btn-secondary"
                style={{ padding: "5px 10px", fontSize: 12 }}
                onClick={() => downloadProtectedFile(`/merchants/${myStore.id}/reports/settlements?format=csv`, `${myStore.merchant_code}-settlements.csv`)}
              >
                <Download size={13} /> Export CSV
              </button>
              <button
                className="btn btn-secondary"
                style={{ padding: "5px 10px", fontSize: 12 }}
                onClick={() => downloadProtectedFile(`/merchants/${myStore.id}/reports/settlements?format=json`, `${myStore.merchant_code}-settlements.json`)}
              >
                <Download size={13} /> Export JSON
              </button>
            </div>
          </div>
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
                          <button
                            className="btn btn-secondary"
                            style={{ padding: "5px 10px", fontSize: 12 }}
                            onClick={() => void rotateWebhookSecret(m)}
                            title={`Rotate HMAC webhook signing key (current v${m.webhook_key_version ?? 1})`}
                          >
                            <KeyRound size={12} /> Key v{m.webhook_key_version ?? 1}
                          </button>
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
