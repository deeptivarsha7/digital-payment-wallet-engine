import React, { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { ArrowRightLeft, Plus, RefreshCw, ShieldCheck } from "lucide-react";
import { AppLayout } from "../components/Layout";
import { parseMajorToMinorStrict, StatusBadge } from "../components/StatusBadge";
import { StepUpModal } from "../components/StepUpModal";
import { useAuth } from "../context/AuthContext";
import { apiRequest, ApiError } from "../services/api";
import { loadOrCreateIdempotencyKey, rotateIdempotencyKey } from "../utils/idempotency";
import type { FxConversionHistoryItem, FxQuoteResponse, FxRateBoardItem } from "../types";

export const FxExchangePage: React.FC = () => {
  const { wallets, refreshAll, realtimeVersion } = useAuth();
  const [srcWalletId, setSrcWalletId] = useState("");
  const [dstWalletId, setDstWalletId] = useState("");
  const [amount, setAmount] = useState("1000");
  const [quote, setQuote] = useState<FxQuoteResponse | null>(null);
  const [secondsLeft, setSecondsLeft] = useState(0);
  const [rates, setRates] = useState<FxRateBoardItem[]>([]);
  const [history, setHistory] = useState<FxConversionHistoryItem[]>([]);
  const [idemKey, setIdemKey] = useState(() => loadOrCreateIdempotencyKey("fx-convert"));
  const [result, setResult] = useState<Record<string, unknown> | null>(null);
  const [stepUpOpen, setStepUpOpen] = useState(false);
  const [stepUpReasons, setStepUpReasons] = useState<string[]>([]);
  const [quickCurrency, setQuickCurrency] = useState("USD");
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const srcWallet = wallets.find((w) => w.id === srcWalletId) || wallets.find((w) => w.is_default) || wallets[0];
  const otherWallets = wallets.filter((w) => w.id !== srcWallet?.id && w.currency !== srcWallet?.currency);
  const dstWallet = otherWallets.find((w) => w.id === dstWalletId) || otherWallets[0];

  const loadMeta = () => {
    apiRequest<{ items: FxConversionHistoryItem[] }>("/fx/conversions")
      .then((r) => setHistory(r.items))
      .catch(() => {});
    if (srcWallet) {
      apiRequest<{ rates: FxRateBoardItem[] }>(`/fx/rates?base=${srcWallet.currency}`)
        .then((r) => setRates(r.rates))
        .catch(() => {});
    }
  };

  useEffect(loadMeta, [srcWallet?.currency, realtimeVersion]);

  useEffect(() => {
    if (!quote) {
      setSecondsLeft(0);
      return;
    }
    const tick = () => {
      const rem = Math.max(0, Math.floor((new Date(quote.expires_at).getTime() - Date.now()) / 1000));
      setSecondsLeft(rem);
    };
    tick();
    const timer = window.setInterval(tick, 1000);
    return () => window.clearInterval(timer);
  }, [quote]);

  const requestQuote = async (clearSuccess = false) => {
    if (!srcWallet || !dstWallet) return;
    setErr(null);
    if (clearSuccess) setMsg(null);
    try {
      const minor = parseMajorToMinorStrict(amount, srcWallet.currency);
      const q = await apiRequest<FxQuoteResponse>("/fx/quote", {
        method: "POST",
        body: {
          source_currency: srcWallet.currency,
          target_currency: dstWallet.currency,
          gross_source_minor: minor,
        },
      });
      setQuote(q);
    } catch (e2) {
      setQuote(null);
      setErr(e2 instanceof ApiError || e2 instanceof Error ? e2.message : "Could not calculate FX quote.");
    }
  };

  useEffect(() => {
    setQuote(null);
    if (!srcWallet || !dstWallet || !amount.trim()) {
      return;
    }
    const t = window.setTimeout(() => {
      void requestQuote();
    }, 280);
    return () => window.clearTimeout(t);
  }, [srcWallet?.id, dstWallet?.id, amount]);

  const executeConversion = async (authOpts: { stepUpToken?: string; transactionPin?: string } = {}) => {
    if (!srcWallet || !dstWallet) return;
    setErr(null);
    setMsg(null);
    setLoading(true);
    try {
      const minor = parseMajorToMinorStrict(amount, srcWallet.currency);
      const quoteMatches =
        quote !== null &&
        secondsLeft > 5 &&
        quote.gross_source_minor === minor &&
        quote.source_currency === srcWallet.currency &&
        quote.target_currency === dstWallet.currency;
      const res = await apiRequest<Record<string, unknown>>("/fx/convert", {
        method: "POST",
        idempotencyKey: idemKey,
        stepUpToken: authOpts.stepUpToken,
        transactionPin: authOpts.transactionPin,
        body: {
          source_wallet_id: srcWallet.id,
          destination_wallet_id: dstWallet.id,
          gross_source_minor: minor,
          quote_id: quoteMatches ? quote.id : undefined,
        },
      });
      setResult(res);
      setIdemKey(rotateIdempotencyKey("fx-convert"));
      setMsg(
        `Converted ${String(res.gross_source_formatted)} to ${String(res.target_amount_formatted)} (${String(res.conversion_reference)}).`
      );
      await refreshAll();
      loadMeta();
      void requestQuote();
    } catch (e2) {
      if (e2 instanceof ApiError && e2.status === 428) {
        setStepUpReasons((e2.details?.reason_codes as string[]) || ["STEP_UP_REQUIRED"]);
        setStepUpOpen(true);
      } else {
        setErr(e2 instanceof ApiError || e2 instanceof Error ? e2.message : "FX conversion failed.");
      }
    } finally {
      setLoading(false);
    }
  };

  const quickCreateWallet = async () => {
    setErr(null);
    setMsg(null);
    try {
      const created = await apiRequest<{ id: string }>("/wallets", {
        method: "POST",
        body: { currency: quickCurrency, label: `Global ${quickCurrency} Vault` },
      });
      await refreshAll();
      setDstWalletId(created.id);
      setMsg(`Opened ${quickCurrency} multi-currency wallet.`);
    } catch (e2) {
      setErr(e2 instanceof ApiError ? e2.message : "Could not create wallet.");
    }
  };

  const swapDirections = () => {
    if (!srcWallet || !dstWallet) return;
    setSrcWalletId(dstWallet.id);
    setDstWalletId(srcWallet.id);
    setQuote(null);
  };

  return (
    <AppLayout
      title="Multi-Currency FX Exchange"
      subtitle="Convert balances instantly across 8 global currencies with dual balanced ledger batches"
    >
      {msg && <div className="alert alert-success">{msg}</div>}
      {err && <div className="alert alert-error">{err}</div>}

      <div className="grid-2" style={{ alignItems: "start", marginBottom: 22 }}>
        <div className="card">
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 14 }}>
            <h3 style={{ margin: 0 }}>Currency Converter</h3>
            {quote && (
              <span className={`badge ${secondsLeft > 15 ? "badge-success" : "badge-warning"}`}>
                Rate Lock: {secondsLeft}s
              </span>
            )}
          </div>

          {otherWallets.length === 0 ? (
            <div className="surface-inset" style={{ padding: 18 }}>
              <div style={{ fontWeight: 700, marginBottom: 6 }}>Open a Second Currency Wallet to Swap</div>
              <p style={{ margin: "0 0 12px", fontSize: 13, color: "var(--text-secondary)" }}>
                You currently hold only {srcWallet?.currency || "INR"} wallets. Add USD, EUR, GBP, SGD, AED, JPY, or BHD in one click to convert currencies live.
              </p>
              <div style={{ display: "flex", gap: 10 }}>
                <select className="select" value={quickCurrency} onChange={(e) => setQuickCurrency(e.target.value)}>
                  {["USD", "EUR", "GBP", "SGD", "AED", "JPY", "BHD"]
                    .filter((c) => c !== srcWallet?.currency)
                    .map((c) => (
                      <option key={c} value={c}>
                        {c} Vault
                      </option>
                    ))}
                </select>
                <button type="button" className="btn btn-primary" onClick={quickCreateWallet}>
                  <Plus size={15} /> Create {quickCurrency} Wallet
                </button>
              </div>
            </div>
          ) : (
            <form
              onSubmit={(e) => {
                e.preventDefault();
                void executeConversion();
              }}
              style={{ display: "flex", flexDirection: "column", gap: 14 }}
            >
              <div>
                <label className="field-label">From Wallet (Debit)</label>
                <select
                  className="select"
                  value={srcWallet?.id || ""}
                  onChange={(e) => setSrcWalletId(e.target.value)}
                >
                  {wallets.map((w) => (
                    <option key={w.id} value={w.id}>
                      {w.currency} · {w.label} ({w.available_formatted})
                    </option>
                  ))}
                </select>
              </div>

              <div style={{ display: "flex", alignItems: "flex-end", gap: 10 }}>
                <div style={{ flex: 1 }}>
                  <label className="field-label">Amount to Convert ({srcWallet?.currency})</label>
                  <input
                    className="input tabular"
                    type="number"
                    step={srcWallet?.currency === "JPY" ? "1" : srcWallet?.currency === "BHD" ? "0.001" : "0.01"}
                    min={srcWallet?.currency === "JPY" ? "1" : srcWallet?.currency === "BHD" ? "0.001" : "0.01"}
                    required
                    value={amount}
                    onChange={(e) => setAmount(e.target.value)}
                  />
                </div>
                <button
                  type="button"
                  className="btn btn-secondary"
                  onClick={swapDirections}
                  title="Swap currency direction"
                  style={{ height: 42 }}
                >
                  <ArrowRightLeft size={16} />
                </button>
              </div>

              <div>
                <label className="field-label">To Wallet (Credit)</label>
                <select
                  className="select"
                  value={dstWallet?.id || ""}
                  onChange={(e) => setDstWalletId(e.target.value)}
                >
                  {otherWallets.map((w) => (
                    <option key={w.id} value={w.id}>
                      {w.currency} · {w.label} ({w.available_formatted})
                    </option>
                  ))}
                </select>
              </div>

              {quote && (
                <div className="surface-inset" style={{ padding: 14 }}>
                  <div style={{ display: "flex", justifyContent: "space-between", fontSize: 12.5, marginBottom: 6 }}>
                    <span style={{ color: "var(--text-secondary)" }}>Mid-Market Rate</span>
                    <span className="mono" style={{ fontWeight: 700 }}>
                      1 {quote.source_currency} = {quote.exchange_rate} {quote.target_currency}
                    </span>
                  </div>
                  <div style={{ display: "flex", justifyContent: "space-between", fontSize: 12.5, marginBottom: 6 }}>
                    <span style={{ color: "var(--text-secondary)" }}>Transparent FX Fee (0.35%)</span>
                    <span className="tabular" style={{ fontWeight: 600 }}>{quote.fee_formatted}</span>
                  </div>
                  <div style={{ display: "flex", justifyContent: "space-between", fontSize: 12.5, marginBottom: 8 }}>
                    <span style={{ color: "var(--text-secondary)" }}>Net Converted Amount</span>
                    <span className="tabular" style={{ fontWeight: 600 }}>{quote.net_source_formatted}</span>
                  </div>
                  <div
                    style={{
                      display: "flex",
                      justifyContent: "space-between",
                      alignItems: "center",
                      paddingTop: 10,
                      borderTop: "1px solid var(--border-subtle)",
                    }}
                  >
                    <span style={{ fontWeight: 700, fontSize: 13 }}>You Receive Instantly</span>
                    <span className="tabular" style={{ fontSize: 22, fontWeight: 800, color: "var(--color-success)" }}>
                      {quote.target_amount_formatted}
                    </span>
                  </div>
                </div>
              )}

              <div style={{ display: "flex", gap: 10 }}>
                <button className="btn btn-primary" type="submit" disabled={loading || !quote} style={{ flex: 1 }}>
                  {loading ? "Converting..." : "Convert Currency Now"}
                </button>
                <button type="button" className="btn btn-secondary" onClick={() => void requestQuote(true)} title="Refresh FX Quote">
                  <RefreshCw size={15} /> Refresh Rate
                </button>
              </div>
            </form>
          )}

          {result && (
            <div className="alert alert-info" style={{ marginTop: 14, marginBottom: 0 }}>
              <div style={{ fontWeight: 700, marginBottom: 4 }}>Atomic Dual-Currency Settlement Complete</div>
              <div style={{ fontSize: 12.5, display: "flex", gap: 12, flexWrap: "wrap" }}>
                <Link to={`/transactions/${String(result.sell_transaction_id)}`} style={{ textDecoration: "underline" }}>
                  Sell Receipt ({String(result.sell_transaction_reference)})
                </Link>
                <Link to={`/transactions/${String(result.buy_transaction_id)}`} style={{ textDecoration: "underline" }}>
                  Buy Receipt ({String(result.buy_transaction_reference)})
                </Link>
              </div>
            </div>
          )}
        </div>

        <div style={{ display: "flex", flexDirection: "column", gap: 20 }}>
          <div className="card">
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 12 }}>
              <h3 style={{ margin: 0 }}>Simulated Reference Rates (Base: {srcWallet?.currency || "INR"})</h3>
              <span className="badge badge-info">
                <ShieldCheck size={12} /> 0-Float Decimal Precision
              </span>
            </div>
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr>
                    <th>Currency</th>
                    <th style={{ textAlign: "right" }}>1 {srcWallet?.currency || "INR"} → Target</th>
                    <th style={{ textAlign: "right" }}>1 Target → {srcWallet?.currency || "INR"}</th>
                  </tr>
                </thead>
                <tbody>
                  {rates.map((r) => (
                    <tr key={r.currency}>
                      <td>
                        <strong>{r.currency}</strong> <span style={{ color: "var(--text-muted)", fontSize: 12 }}>{r.name}</span>
                      </td>
                      <td className="mono tabular" style={{ textAlign: "right", fontWeight: 600 }}>
                        {r.symbol} {r.rate_from_base}
                      </td>
                      <td className="mono tabular" style={{ textAlign: "right", color: "var(--text-secondary)" }}>
                        {r.inverse_to_base}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          <div className="card">
            <h3 style={{ margin: "0 0 12px" }}>Recent FX Conversions</h3>
            {history.length === 0 ? (
              <div className="surface-inset" style={{ padding: 14, color: "var(--text-muted)", fontSize: 13 }}>
                No currency conversions executed yet.
              </div>
            ) : (
              <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                {history.map((c) => (
                  <div key={c.id} className="surface-inset" style={{ padding: 11, display: "flex", justifyContent: "space-between", alignItems: "center", gap: 10 }}>
                    <div>
                      <div className="mono" style={{ fontSize: 12, color: "var(--text-accent)", fontWeight: 700 }}>
                        {c.conversion_reference} · {c.source_currency} → {c.target_currency}
                      </div>
                      <div style={{ fontSize: 12.5, color: "var(--text-secondary)" }}>
                        {c.gross_source_formatted} → <strong>{c.target_amount_formatted}</strong> (Fee {c.fee_formatted})
                      </div>
                      <div style={{ fontSize: 11.5, display: "flex", gap: 10, marginTop: 3 }}>
                        <Link to={`/transactions/${c.sell_transaction_id}`} style={{ textDecoration: "underline" }}>Sell Leg</Link>
                        <Link to={`/transactions/${c.buy_transaction_id}`} style={{ textDecoration: "underline" }}>Buy Leg</Link>
                      </div>
                    </div>
                    <StatusBadge status="SUCCEEDED" />
                  </div>
                ))}
              </div>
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
          void executeConversion({ stepUpToken: tok });
        }}
        onPinSubmitted={(pin) => {
          setStepUpOpen(false);
          void executeConversion({ transactionPin: pin });
        }}
      />
    </AppLayout>
  );
};
