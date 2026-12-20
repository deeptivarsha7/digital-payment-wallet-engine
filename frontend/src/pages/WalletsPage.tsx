import React, { useState } from "react";
import { CheckCircle2, Lock, Plus, ShieldCheck, Unlock } from "lucide-react";
import { AppLayout } from "../components/Layout";
import { parseMajorToMinorStrict, StatusBadge } from "../components/StatusBadge";
import { StepUpModal } from "../components/StepUpModal";
import { useAuth } from "../context/AuthContext";
import { apiRequest, ApiError } from "../services/api";

export const WalletsPage: React.FC = () => {
  const { wallets, refreshAll } = useAuth();
  const [currency, setCurrency] = useState("USD");
  const [label, setLabel] = useState("Multi-Currency");
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [verifyReport, setVerifyReport] = useState<Record<string, unknown> | null>(null);
  const [unfreezeTarget, setUnfreezeTarget] = useState<string | null>(null);
  const [stepUpOpen, setStepUpOpen] = useState(false);
  const [stepUpReasons, setStepUpReasons] = useState<string[]>([]);

  const [limitWalletId, setLimitWalletId] = useState("");
  const [perTx, setPerTx] = useState("100000");
  const [daily, setDaily] = useState("250000");
  const [monthly, setMonthly] = useState("1000000");
  const [stepUpAbove, setStepUpAbove] = useState("50000");

  const createWallet = async (e: React.FormEvent) => {
    e.preventDefault();
    setMsg(null);
    setErr(null);
    try {
      await apiRequest("/wallets", { method: "POST", body: { currency, label } });
      await refreshAll();
      setMsg(`Created ${currency} wallet '${label}'.`);
    } catch (e2) {
      setErr(e2 instanceof ApiError ? e2.message : "Could not create wallet.");
    }
  };

  const freezeWallet = async (walletId: string) => {
    setErr(null);
    try {
      await apiRequest(`/wallets/${walletId}/freeze`, {
        method: "POST",
        body: { reason: "Customer initiated freeze from Wallets & Limits" },
      });
      await refreshAll();
      setMsg("Wallet frozen. Outgoing payments are paused until you authorize an unfreeze.");
    } catch (e2) {
      setErr(e2 instanceof ApiError ? e2.message : "Freeze failed.");
    }
  };

  const unfreezeWallet = async (walletId: string, stepUpToken?: string) => {
    setErr(null);
    setMsg(null);
    try {
      await apiRequest(`/wallets/${walletId}/unfreeze`, {
        method: "POST",
        stepUpToken,
      });
      await refreshAll();
      setMsg("Wallet unfrozen and restored to ACTIVE.");
    } catch (e2) {
      if (e2 instanceof ApiError && e2.status === 428) {
        setUnfreezeTarget(walletId);
        setStepUpReasons((e2.details?.reason_codes as string[]) || ["WALLET_UNFREEZE_STEP_UP"]);
        setStepUpOpen(true);
      } else {
        setErr(e2 instanceof ApiError ? e2.message : "Unfreeze failed.");
      }
    }
  };

  const verifyLedger = async (walletId: string) => {
    setErr(null);
    try {
      const report = await apiRequest<Record<string, unknown>>(`/wallets/${walletId}/verify-ledger`);
      setVerifyReport(report);
    } catch (e2) {
      setErr(e2 instanceof ApiError ? e2.message : "Verification failed.");
    }
  };

  const updateLimits = async (e: React.FormEvent) => {
    e.preventDefault();
    const wid = limitWalletId || wallets[0]?.id;
    if (!wid) return;
    setErr(null);
    setMsg(null);
    try {
      const w = wallets.find((x) => x.id === wid);
      const curr = w?.currency || "INR";
      const stepUpMinor = stepUpAbove.trim() === "0" ? 0 : parseMajorToMinorStrict(stepUpAbove, curr);
      await apiRequest(`/wallets/${wid}/limits`, {
        method: "PUT",
        body: {
          per_transaction_limit_minor: parseMajorToMinorStrict(perTx, curr),
          daily_limit_minor: parseMajorToMinorStrict(daily, curr),
          monthly_limit_minor: parseMajorToMinorStrict(monthly, curr),
          require_step_up_above_minor: stepUpMinor,
        },
      });
      await refreshAll();
      setMsg("Spending limits updated and saved.");
    } catch (e2) {
      setErr(e2 instanceof ApiError || e2 instanceof Error ? e2.message : "Limit update failed.");
    }
  };

  return (
    <AppLayout title="Wallets & Limits" subtitle="Manage multi-currency wallets, spending limits, freeze status, and balance verification">
      {msg && <div className="alert alert-success">{msg}</div>}
      {err && <div className="alert alert-error">{err}</div>}

      <div className="grid-2" style={{ marginBottom: 22 }}>
        {wallets.map((w) => {
          const isPrimary = w.is_default;
          const symbolMap: Record<string, string> = {
            INR: "₹",
            USD: "$",
            EUR: "€",
            GBP: "£",
            SGD: "S$",
            AED: "د.إ",
            JPY: "¥",
          };
          const badgeSym = symbolMap[w.currency] || w.currency;
          return (
            <div
              key={w.id}
              className={`card feature-card ${isPrimary ? "card-hero" : ""}`}
              style={{ display: "flex", flexDirection: "column" }}
            >
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 12 }}>
                <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
                  <div
                    className="mono"
                    style={{
                      width: 40,
                      height: 40,
                      borderRadius: 12,
                      display: "grid",
                      placeItems: "center",
                      fontWeight: 800,
                      fontSize: 15,
                      background: isPrimary ? "rgba(255,255,255,0.14)" : "linear-gradient(135deg, #eff6ff, #e0e7ff)",
                      color: isPrimary ? "#fde68a" : "#1d4ed8",
                      border: isPrimary ? "1px solid rgba(255,255,255,0.22)" : "1px solid rgba(37,99,235,0.18)",
                    }}
                  >
                    {badgeSym}
                  </div>
                  <div>
                    <div style={{ fontWeight: 700, fontSize: 16.5, display: "flex", alignItems: "center", gap: 8 }}>
                      <span>
                        {w.currency} · {w.label}
                      </span>
                      {isPrimary && (
                        <span
                          style={{
                            fontSize: 10,
                            fontWeight: 700,
                            letterSpacing: "0.06em",
                            padding: "2px 8px",
                            borderRadius: 999,
                            background: "rgba(255,255,255,0.16)",
                            color: "#fde68a",
                          }}
                        >
                          PRIMARY
                        </span>
                      )}
                    </div>
                    <div className="mono" style={{ fontSize: 12, color: isPrimary ? "#93c5fd" : "var(--text-muted)", marginTop: 2 }}>
                      {w.wallet_reference}
                    </div>
                  </div>
                </div>
                <StatusBadge status={w.status} />
              </div>

              <div
                className="grid-3"
                style={{
                  margin: "14px 0",
                  padding: "13px",
                  borderRadius: 12,
                  background: isPrimary ? "rgba(255,255,255,0.08)" : "var(--bg-subtle)",
                  border: isPrimary ? "1px solid rgba(255,255,255,0.14)" : "1px solid var(--border-subtle)",
                }}
              >
                <div>
                  <div style={{ fontSize: 10.5, letterSpacing: "0.05em", color: isPrimary ? "#94a3b8" : "var(--text-muted)" }}>
                    AVAILABLE
                  </div>
                  <div className="tabular" style={{ fontWeight: 700, color: isPrimary ? "#6ee7b7" : "var(--color-success)", marginTop: 2 }}>
                    {w.available_formatted}
                  </div>
                </div>
                <div>
                  <div style={{ fontSize: 10.5, letterSpacing: "0.05em", color: isPrimary ? "#94a3b8" : "var(--text-muted)" }}>
                    HELD
                  </div>
                  <div className="tabular" style={{ fontWeight: 700, color: isPrimary ? "#fcd34d" : "var(--color-warning)", marginTop: 2 }}>
                    {w.held_formatted}
                  </div>
                </div>
                <div>
                  <div style={{ fontSize: 10.5, letterSpacing: "0.05em", color: isPrimary ? "#94a3b8" : "var(--text-muted)" }}>
                    TOTAL
                  </div>
                  <div className="tabular" style={{ fontWeight: 700, color: isPrimary ? "#ffffff" : "var(--text-primary)", marginTop: 2 }}>
                    {w.total_formatted}
                  </div>
                </div>
              </div>

              {w.frozen_reason && (
                <div style={{ fontSize: 12, color: isPrimary ? "#fda4af" : "var(--color-danger)", marginBottom: 10 }}>
                  Frozen Reason: {w.frozen_reason}
                </div>
              )}

              <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginTop: "auto", paddingTop: 4 }}>
                <button className="btn btn-secondary" onClick={() => verifyLedger(w.id)}>
                  <ShieldCheck size={15} color={isPrimary ? "#6ee7b7" : "#047857"} /> Verify Balance Proof
                </button>
                {w.status === "ACTIVE" && (
                  <button className="btn btn-danger" onClick={() => freezeWallet(w.id)}>
                    <Lock size={15} /> Freeze Wallet
                  </button>
                )}
                {w.status === "FROZEN" && (
                  <button className="btn btn-primary" onClick={() => unfreezeWallet(w.id)}>
                    <Unlock size={15} /> Unfreeze Wallet
                  </button>
                )}
              </div>
            </div>
          );
        })}
      </div>

      {verifyReport && (
        <div className="card" style={{ marginBottom: 22, borderColor: "var(--border-accent)" }}>
          <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 10 }}>
            <CheckCircle2 size={18} color="#047857" />
            <h3 style={{ margin: 0, fontSize: 15 }}>
              Verified Balance Proof — {String(verifyReport.wallet_reference)}
            </h3>
          </div>
          <pre className="mono code-block" style={{ margin: 0 }}>
            {JSON.stringify(verifyReport, null, 2)}
          </pre>
        </div>
      )}

      <div className="grid-2" style={{ alignItems: "start" }}>
        <div className="card">
          <h3 style={{ margin: "0 0 12px", fontSize: 16 }}>Open Multi-Currency Wallet</h3>
          <form onSubmit={createWallet} style={{ display: "flex", flexDirection: "column", gap: 12 }}>
            <div className="grid-2">
              <div>
                <label className="field-label">Currency</label>
                <select className="select" value={currency} onChange={(e) => setCurrency(e.target.value)}>
                  <option value="USD">USD ($)</option>
                  <option value="EUR">EUR (€)</option>
                  <option value="GBP">GBP (£)</option>
                  <option value="SGD">SGD (S$)</option>
                  <option value="AED">AED (د.إ)</option>
                  <option value="JPY">JPY (¥)</option>
                  <option value="INR">INR (₹)</option>
                </select>
              </div>
              <div>
                <label className="field-label">Wallet Name</label>
                <input className="input" required value={label} onChange={(e) => setLabel(e.target.value)} />
              </div>
            </div>
            <button className="btn btn-primary" type="submit">
              <Plus size={15} /> Create Currency Wallet
            </button>
          </form>
        </div>

        <div className="card">
          <h3 style={{ margin: "0 0 12px", fontSize: 16 }}>Spending & Security Limits</h3>
          <form onSubmit={updateLimits} style={{ display: "flex", flexDirection: "column", gap: 10 }}>
            <div>
              <label className="field-label">Wallet</label>
              <select
                className="select"
                value={limitWalletId || wallets[0]?.id || ""}
                onChange={(e) => setLimitWalletId(e.target.value)}
              >
                {wallets.map((w) => (
                  <option key={w.id} value={w.id}>
                    {w.currency} · {w.label}
                  </option>
                ))}
              </select>
            </div>
            <div className="grid-2">
              <div>
                <label className="field-label">Per-Transfer Limit</label>
                <input className="input tabular" type="number" min="1" value={perTx} onChange={(e) => setPerTx(e.target.value)} />
              </div>
              <div>
                <label className="field-label">Daily Limit</label>
                <input className="input tabular" type="number" min="1" value={daily} onChange={(e) => setDaily(e.target.value)} />
              </div>
              <div>
                <label className="field-label">Monthly Limit</label>
                <input className="input tabular" type="number" min="1" value={monthly} onChange={(e) => setMonthly(e.target.value)} />
              </div>
              <div>
                <label className="field-label">2FA Check Threshold</label>
                <input className="input tabular" type="number" min="0" value={stepUpAbove} onChange={(e) => setStepUpAbove(e.target.value)} />
              </div>
            </div>
            <button className="btn btn-secondary" type="submit">
              Save Spending Limits
            </button>
          </form>
        </div>
      </div>
      <StepUpModal
        open={stepUpOpen}
        reasonCodes={stepUpReasons}
        onClose={() => setStepUpOpen(false)}
        onVerified={(tok) => {
          setStepUpOpen(false);
          if (unfreezeTarget) unfreezeWallet(unfreezeTarget, tok);
        }}
      />
    </AppLayout>
  );
};
