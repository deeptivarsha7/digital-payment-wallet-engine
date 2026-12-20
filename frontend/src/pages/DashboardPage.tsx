import React, { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import {
  AlertTriangle,
  ArrowDownLeft,
  ArrowLeftRight,
  ArrowUpRight,
  Building2,
  CreditCard,
  Globe,
  QrCode,
  ScanLine,
  ShieldCheck,
  Trash2,
  Wallet as WalletIcon,
} from "lucide-react";
import { AppLayout } from "../components/Layout";
import { ReceiveQrModal } from "../components/ReceiveQrModal";
import { ScanQrModal } from "../components/ScanQrModal";
import { parseMajorToMinorStrict, StatusBadge } from "../components/StatusBadge";
import { useAuth } from "../context/AuthContext";
import { apiRequest } from "../services/api";
import type { CashflowSummary, PortfolioSummary, TransactionItem } from "../types";
import { stepForCurrency } from "../utils/currency";

interface SpendingData {
  currency: string;
  total_spent_minor: number;
  total_spent_formatted?: string;
  categories: Array<{ category: string; spent_minor: number; spent_formatted: string; tx_count: number }>;
  budgets: Array<{
    id: string;
    category: string;
    utilization_percent: number;
    over_budget: boolean;
    spent_formatted: string;
    monthly_limit_formatted: string;
  }>;
}

export const DashboardPage: React.FC = () => {
  const { user, wallets, notifications, realtimeVersion } = useAuth();
  const [selectedWalletId, setSelectedWalletId] = useState<string>("");
  const [portfolioBase, setPortfolioBase] = useState<string>("INR");
  const [portfolio, setPortfolio] = useState<PortfolioSummary | null>(null);
  const [cashflow, setCashflow] = useState<CashflowSummary | null>(null);
  const [txs, setTxs] = useState<TransactionItem[]>([]);
  const [spending, setSpending] = useState<SpendingData | null>(null);
  const [budgetCat, setBudgetCat] = useState("TRANSFERS");
  const [budgetLimit, setBudgetLimit] = useState("15000");
  const [budgetErr, setBudgetErr] = useState<string | null>(null);
  const [scanOpen, setScanOpen] = useState(false);
  const [receiveQrOpen, setReceiveQrOpen] = useState(false);

  const activeWallet = wallets.find((w) => w.id === selectedWalletId) || wallets.find((w) => w.is_default) || wallets[0];

  const loadSpending = () => {
    if (!activeWallet) return;
    apiRequest<SpendingData>(`/analytics/spending?currency=${activeWallet.currency}`)
      .then(setSpending)
      .catch(() => {});
    apiRequest<CashflowSummary>(`/analytics/cashflow?currency=${activeWallet.currency}&days=14`)
      .then(setCashflow)
      .catch(() => {});
  };

  useEffect(() => {
    apiRequest<{ items: TransactionItem[] }>("/transactions?limit=8")
      .then((res) => setTxs(res.items))
      .catch(() => {});
    apiRequest<PortfolioSummary>(`/analytics/portfolio?base_currency=${portfolioBase}`)
      .then(setPortfolio)
      .catch(() => {});
  }, [wallets, portfolioBase, realtimeVersion]);

  useEffect(loadSpending, [activeWallet, realtimeVersion]);

  const pendingOrUnknown = txs.filter((t) => ["PENDING", "PROCESSING", "UNKNOWN"].includes(t.status));
  const securityAlerts = notifications.filter((n) => n.category === "SECURITY" || n.severity === "ALERT").slice(0, 3);
  const maxCat = Math.max(1, ...(spending?.categories.map((c) => c.spent_minor) || [1]));

  return (
    <AppLayout
      title={`Welcome back, ${user?.full_name.split(" ")[0] || "there"}`}
      subtitle="Overview of your wallet balances, holds, spending, and recent receipts"
    >
      {/* Primary Balance Card */}
      <div className="card card-hero" style={{ marginBottom: 22, padding: 28 }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", flexWrap: "wrap", gap: 16, marginBottom: 18 }}>
          <div>
            <div style={{ display: "flex", alignItems: "center", gap: 10, marginBottom: 8 }}>
              <span style={{ display: "inline-flex", alignItems: "center", gap: 6, fontSize: 12.5, color: "#cbd5e1", fontWeight: 600 }}>
                <WalletIcon size={14} color="#93c5fd" />
                {activeWallet ? `${activeWallet.label} (${activeWallet.wallet_reference})` : "Primary Wallet"}
                {user?.pay_handle && (
                  <span className="mono" style={{ color: "#93c5fd" }}>
                    · @{user.pay_handle}
                  </span>
                )}
              </span>
              {activeWallet && <StatusBadge status={activeWallet.status} />}
            </div>
            <div
              className="tabular"
              style={{ fontSize: 42, fontWeight: 800, letterSpacing: "-0.035em", color: "#ffffff" }}
            >
              {activeWallet?.available_formatted || "₹0.00"}
            </div>
          </div>

          {wallets.length > 1 && (
            <div style={{ minWidth: 230 }}>
              <select
                className="select"
                value={activeWallet?.id || ""}
                onChange={(e) => setSelectedWalletId(e.target.value)}
              >
                {wallets.map((w) => (
                  <option key={w.id} value={w.id}>
                    {w.currency} · {w.label} ({w.available_formatted})
                  </option>
                ))}
              </select>
            </div>
          )}
        </div>

        <div className="grid-3" style={{ gap: 12, marginBottom: 18 }}>
          <div className="nx-stat-glass">
            <div style={{ fontSize: 10.5, letterSpacing: "0.06em", color: "#94a3b8" }}>AVAILABLE TO SPEND</div>
            <div className="tabular" style={{ fontSize: 17, fontWeight: 700, color: "#6ee7b7", marginTop: 3 }}>
              {activeWallet?.available_formatted || "₹0.00"}
            </div>
          </div>
          <div className="nx-stat-glass">
            <div style={{ fontSize: 10.5, letterSpacing: "0.06em", color: "#94a3b8" }}>HELD (RESERVED)</div>
            <div className="tabular" style={{ fontSize: 17, fontWeight: 700, color: "#fcd34d", marginTop: 3 }}>
              {activeWallet?.held_formatted || "₹0.00"}
            </div>
          </div>
          <div className="nx-stat-glass">
            <div style={{ fontSize: 10.5, letterSpacing: "0.06em", color: "#94a3b8" }}>TOTAL LEDGER BALANCE</div>
            <div className="tabular" style={{ fontSize: 17, fontWeight: 700, color: "#ffffff", marginTop: 3 }}>
              {activeWallet?.total_formatted || "₹0.00"}
            </div>
          </div>
        </div>

        <div
          style={{
            display: "flex",
            gap: 10,
            flexWrap: "wrap",
            paddingTop: 18,
            borderTop: "1px solid rgba(255, 255, 255, 0.12)",
          }}
        >
          <button type="button" className="btn btn-primary" onClick={() => setScanOpen(true)}>
            <ScanLine size={15} /> Scan &amp; Pay
          </button>
          <button type="button" className="btn btn-secondary" onClick={() => setReceiveQrOpen(true)}>
            <QrCode size={15} /> My QR
          </button>
          <Link to="/add-money" className="btn btn-secondary">
            <ArrowDownLeft size={15} /> Add Money
          </Link>
          <Link to="/send" className="btn btn-secondary">
            <ArrowUpRight size={15} /> Send
          </Link>
          <Link to="/requests" className="btn btn-secondary">
            <ArrowLeftRight size={15} /> Request / Split
          </Link>
          <Link to="/withdraw" className="btn btn-secondary">
            <CreditCard size={15} /> Withdraw
          </Link>
          <Link to="/merchants" className="btn btn-secondary">
            <Building2 size={15} /> Pay Merchant
          </Link>
          <Link to="/exchange" className="btn btn-secondary">
            <Globe size={15} /> FX Exchange
          </Link>
        </div>
      </div>

      {user && (!user.email_verified || !user.phone_verified || !user.has_transaction_pin) && (
        <div
          className="card"
          style={{
            marginBottom: 20,
            padding: "14px 20px",
            display: "flex",
            justifyContent: "space-between",
            alignItems: "center",
            flexWrap: "wrap",
            gap: 12,
            borderColor: "#bfdbfe",
            background: "#f8fbff",
          }}
        >
          <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
            <ShieldCheck size={18} color="#2563eb" />
            <div>
              <div style={{ fontWeight: 700, fontSize: 13.5 }}>Complete Your Wallet Protection</div>
              <div style={{ fontSize: 12, color: "var(--text-secondary)" }}>
                {!user.has_transaction_pin ? "Set a 4-6 digit Transaction PIN · " : ""}
                {!user.email_verified || !user.phone_verified ? "Verify email & phone OTP to unlock trusted badges" : ""}
              </div>
            </div>
          </div>
          <div style={{ display: "flex", gap: 8 }}>
            {!user.has_transaction_pin && (
              <Link to="/security" className="btn btn-primary" style={{ padding: "6px 12px", fontSize: 12 }}>
                Set Transaction PIN
              </Link>
            )}
            {(!user.email_verified || !user.phone_verified) && (
              <Link to="/profile" className="btn btn-secondary" style={{ padding: "6px 12px", fontSize: 12 }}>
                Verify Contact OTPs
              </Link>
            )}
          </div>
        </div>
      )}

      {/* Multi-Currency Portfolio Net Worth & 14-Day Cashflow Chart */}
      <div className="grid-2" style={{ marginBottom: 22 }}>
        <div className="card">
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 10 }}>
            <div>
              <h3 style={{ margin: 0, fontSize: 16 }}>Multi-Currency Net Worth</h3>
              <div style={{ fontSize: 12, color: "var(--text-muted)" }}>Consolidated at mid-market reference rates</div>
            </div>
            <select
              className="select"
              style={{ width: 92, padding: "5px 8px", fontSize: 12 }}
              value={portfolioBase}
              onChange={(e) => setPortfolioBase(e.target.value)}
              aria-label="Portfolio valuation base currency"
            >
              {["INR", "USD", "EUR", "GBP", "SGD", "AED", "JPY", "BHD"].map((c) => (
                <option key={c} value={c}>{c}</option>
              ))}
            </select>
          </div>
          <div className="tabular" style={{ fontSize: 28, fontWeight: 800, color: "var(--text-primary)", marginBottom: 12 }}>
            {portfolio?.total_portfolio_formatted || activeWallet?.total_formatted || "₹0.00"}
          </div>
          {portfolio && portfolio.breakdown.length > 0 && (
            <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
              <div style={{ display: "flex", height: 9, borderRadius: 99, overflow: "hidden", background: "#e2e8f0" }}>
                {portfolio.breakdown.map((b, idx) => {
                  const colors = ["#2563eb", "#06b6d4", "#10b981", "#6366f1", "#f59e0b"];
                  return (
                    <div
                      key={b.wallet_id}
                      style={{
                        width: `${Math.max(4, b.share_percent)}%`,
                        background: colors[idx % colors.length],
                      }}
                      title={`${b.currency}: ${b.converted_total_formatted} (${b.share_percent}%)`}
                    />
                  );
                })}
              </div>
              <div style={{ display: "flex", flexWrap: "wrap", gap: 8 }}>
                {portfolio.breakdown.map((b) => (
                  <div key={b.wallet_id} className="surface-inset" style={{ padding: "5px 10px", fontSize: 11.5 }}>
                    <strong>{b.currency}</strong> {b.native_total_formatted}{" "}
                    <span style={{ color: "var(--text-muted)" }}>({b.share_percent}%)</span>
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>

        <div className="card">
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 10 }}>
            <div>
              <h3 style={{ margin: 0, fontSize: 16 }}>14-Day Cashflow ({activeWallet?.currency || "INR"})</h3>
              <div style={{ fontSize: 12, color: "var(--text-muted)" }}>Settled inflows vs outgoing spend</div>
            </div>
            <div style={{ textAlign: "right", fontSize: 11.5 }}>
              <span style={{ color: "var(--color-success)", fontWeight: 700 }}>+{cashflow?.total_inflow_formatted || "0"}</span>
              {" · "}
              <span style={{ color: "var(--text-accent)", fontWeight: 700 }}>-{cashflow?.total_outflow_formatted || "0"}</span>
            </div>
          </div>
          {cashflow && (() => {
            const maxVal = Math.max(1, ...cashflow.series.map((d) => Math.max(d.inflow_minor, d.outflow_minor)));
            return (
              <svg viewBox="0 0 420 118" style={{ width: "100%", height: 118, display: "block" }} role="img" aria-label="14 day cashflow chart">
                {cashflow.series.map((pt, idx) => {
                  const xBase = idx * 29 + 10;
                  const inH = pt.inflow_minor > 0 ? Math.max(5, Math.round((pt.inflow_minor / maxVal) * 82)) : 2;
                  const outH = pt.outflow_minor > 0 ? Math.max(5, Math.round((pt.outflow_minor / maxVal) * 82)) : 2;
                  return (
                    <g key={pt.date}>
                      <rect x={xBase} y={94 - inH} width={9} height={inH} rx={3} fill="#10b981">
                        <title>{`${pt.date} Inflow: ${pt.inflow_formatted}`}</title>
                      </rect>
                      <rect x={xBase + 11} y={94 - outH} width={9} height={outH} rx={3} fill="#3b82f6">
                        <title>{`${pt.date} Outflow: ${pt.outflow_formatted}`}</title>
                      </rect>
                      {idx % 3 === 0 && (
                        <text x={xBase + 10} y={110} textAnchor="middle" fontSize="9" fill="#64748b">
                          {pt.label}
                        </text>
                      )}
                    </g>
                  );
                })}
              </svg>
            );
          })()}
        </div>
      </div>

      {/* Analytics & Account Status Grid */}
      <div className="grid-2" style={{ marginBottom: 22 }}>
        <div className="card">
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 14 }}>
            <h3 style={{ margin: 0, fontSize: 16 }}>Monthly Spending Breakdown</h3>
            <span className="tabular" style={{ fontSize: 14.5, fontWeight: 700, color: "var(--text-accent)" }}>
              {spending?.total_spent_formatted || "₹0.00"}
            </span>
          </div>
          {!spending || spending.categories.length === 0 ? (
            <div className="surface-inset" style={{ padding: 14, color: "var(--text-muted)", fontSize: 13 }}>
              No outgoing spending recorded this month yet. Categories will appear automatically as you pay or transfer funds.
            </div>
          ) : (
            <div style={{ display: "flex", flexDirection: "column", gap: 11 }}>
              {spending.categories.map((cat) => (
                <div key={cat.category}>
                  <div style={{ display: "flex", justifyContent: "space-between", fontSize: 12.5, marginBottom: 5 }}>
                    <span style={{ fontWeight: 500 }}>
                      {cat.category.replace(/_/g, " ")} ({cat.tx_count})
                    </span>
                    <span className="tabular" style={{ fontWeight: 700 }}>
                      {cat.spent_formatted}
                    </span>
                  </div>
                  <div style={{ height: 8, background: "#e2e8f0", borderRadius: 99, overflow: "hidden" }}>
                    <div
                      style={{
                        height: "100%",
                        width: `${Math.max(6, (cat.spent_minor / maxCat) * 100)}%`,
                        borderRadius: 99,
                        background: "linear-gradient(90deg, #2563eb 0%, #4f46e5 55%, #06b6d4 100%)",
                      }}
                    />
                  </div>
                </div>
              ))}
            </div>
          )}

          <div style={{ marginTop: 18, paddingTop: 14, borderTop: "1px solid var(--border-subtle)" }}>
            <div style={{ fontSize: 12.5, fontWeight: 700, marginBottom: 8 }}>Monthly Category Budgets</div>
            {spending?.budgets && spending.budgets.length > 0 && (
              <div style={{ display: "flex", flexDirection: "column", gap: 8, marginBottom: 12 }}>
                {spending.budgets.map((b) => (
                  <div key={b.id}>
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", fontSize: 12, marginBottom: 3, gap: 6 }}>
                      <span style={{ fontWeight: 500 }}>{b.category.replace(/_/g, " ")}</span>
                      <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                        <span className="tabular" style={{ fontWeight: 600, color: b.over_budget ? "var(--color-danger)" : "var(--color-success)" }}>
                          {b.spent_formatted} / {b.monthly_limit_formatted} ({b.utilization_percent}%)
                        </span>
                        <button
                          type="button"
                          onClick={async () => {
                            await apiRequest(`/analytics/budgets/${b.id}`, { method: "DELETE" });
                            loadSpending();
                          }}
                          title="Delete budget"
                          style={{ border: "none", background: "transparent", cursor: "pointer", padding: 2, color: "var(--text-muted)" }}
                        >
                          <Trash2 size={12} />
                        </button>
                      </div>
                    </div>
                    <div style={{ height: 5, background: "#e2e8f0", borderRadius: 99, overflow: "hidden" }}>
                      <div
                        style={{
                          height: "100%",
                          width: `${Math.min(100, Math.max(4, b.utilization_percent))}%`,
                          borderRadius: 99,
                          background: b.over_budget ? "#e11d48" : "#059669",
                        }}
                      />
                    </div>
                  </div>
                ))}
              </div>
            )}
            <form
              onSubmit={async (e) => {
                e.preventDefault();
                if (!activeWallet) return;
                setBudgetErr(null);
                try {
                  const limitMinor = parseMajorToMinorStrict(budgetLimit, activeWallet.currency);
                  await apiRequest("/analytics/budgets", {
                    method: "PUT",
                    body: {
                      category: budgetCat,
                      currency: activeWallet.currency,
                      monthly_limit_minor: limitMinor,
                    },
                  });
                  loadSpending();
                } catch (err) {
                  setBudgetErr(err instanceof Error ? err.message : "Invalid budget limit.");
                }
              }}
              style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}
            >
              {budgetErr && <div style={{ width: "100%", color: "#f87171", fontSize: 12 }}>{budgetErr}</div>}
              <select className="select" style={{ flex: "1 1 160px", padding: "7px 10px", fontSize: 12.5 }} value={budgetCat} onChange={(e) => setBudgetCat(e.target.value)}>
                <option value="TRANSFERS">Transfers</option>
                <option value="MERCHANT_RETAIL">Merchant & Retail</option>
                <option value="FOOD_DINING">Food & Dining</option>
                <option value="UTILITIES">Utilities & Bills</option>
                <option value="TRAVEL">Travel</option>
              </select>
              <input
                className="input tabular"
                style={{ maxWidth: 110, padding: "6px 8px", fontSize: 12 }}
                type="number"
                step={stepForCurrency(activeWallet?.currency || "INR")}
                min="1"
                value={budgetLimit}
                onChange={(e) => setBudgetLimit(e.target.value)}
              />
              <button className="btn btn-secondary" style={{ padding: "6px 12px", fontSize: 12, whiteSpace: "nowrap" }} type="submit">
                Set Budget
              </button>
            </form>
          </div>
        </div>

        <div className="card">
          <h3 style={{ margin: "0 0 14px", fontSize: 16 }}>Pending Activity & Security</h3>
          {pendingOrUnknown.length === 0 && securityAlerts.length === 0 ? (
            <div className="surface-inset" style={{ padding: 16, display: "flex", alignItems: "center", gap: 10, color: "var(--color-success)", fontWeight: 600, fontSize: 13.5 }}>
              <ShieldCheck size={18} /> Everything is settled cleanly and no security alerts require attention.
            </div>
          ) : (
            <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
              {pendingOrUnknown.map((t) => (
                <Link
                  key={t.id}
                  to={`/transactions/${t.id}`}
                  style={{
                    display: "flex",
                    justifyContent: "space-between",
                    alignItems: "center",
                    padding: "11px 13px",
                    borderRadius: 12,
                    background: "#fffbeb",
                    border: "1px solid #fde68a",
                  }}
                >
                  <div>
                    <div style={{ fontSize: 13, fontWeight: 600 }}>{t.reference}</div>
                    <div style={{ fontSize: 11.5, color: "var(--text-secondary)" }}>{t.description || t.tx_type}</div>
                  </div>
                  <div style={{ textAlign: "right" }}>
                    <div className="tabular" style={{ fontWeight: 700 }}>{t.amount_formatted}</div>
                    <StatusBadge status={t.status} />
                  </div>
                </Link>
              ))}
              {securityAlerts.map((a) => (
                <div
                  key={a.id}
                  style={{
                    display: "flex",
                    alignItems: "flex-start",
                    gap: 10,
                    padding: "11px 13px",
                    borderRadius: 12,
                    background: "#eff6ff",
                    border: "1px solid #bfdbfe",
                  }}
                >
                  <AlertTriangle size={16} color="#1d4ed8" style={{ marginTop: 2 }} />
                  <div>
                    <div style={{ fontSize: 13, fontWeight: 600 }}>{a.title}</div>
                    <div style={{ fontSize: 12, color: "var(--text-secondary)" }}>{a.message}</div>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>

      {/* Recent Transactions */}
      <div className="card">
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 14 }}>
          <div>
            <h3 style={{ margin: 0, fontSize: 16 }}>Recent Activity</h3>
            <div style={{ fontSize: 12.5, color: "var(--text-muted)" }}>Click any reference to view its verified receipt and ledger breakdown</div>
          </div>
          <Link to="/transactions" className="btn btn-secondary">
            View All Activity
          </Link>
        </div>
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th>Reference</th>
                <th>Type</th>
                <th>Description</th>
                <th>Status</th>
                <th style={{ textAlign: "right" }}>Amount</th>
                <th>Time</th>
              </tr>
            </thead>
            <tbody>
              {txs.length === 0 ? (
                <tr>
                  <td colSpan={6} style={{ color: "var(--text-muted)", textAlign: "center", padding: 32 }}>
                    No transactions yet. Use Add Money or Send Money above to make your first payment.
                  </td>
                </tr>
              ) : (
                txs.map((tx) => (
                  <tr key={tx.id}>
                    <td>
                      <Link to={`/transactions/${tx.id}`} className="mono" style={{ color: "var(--text-accent)", fontWeight: 600 }}>
                        {tx.reference}
                      </Link>
                    </td>
                    <td>{tx.tx_type.replace(/_/g, " ")}</td>
                    <td style={{ color: "var(--text-secondary)" }}>{tx.description || "-"}</td>
                    <td>
                      <StatusBadge status={tx.status} />
                    </td>
                    <td
                      className="tabular"
                      style={{
                        textAlign: "right",
                        fontWeight: 700,
                        color: tx.direction === "INCOMING" ? "var(--color-success)" : tx.direction === "OUTGOING" ? "var(--text-primary)" : "var(--text-muted)",
                      }}
                    >
                      {tx.direction === "INCOMING" ? "+" : tx.direction === "OUTGOING" ? "-" : ""}
                      {tx.amount_formatted}
                    </td>
                    <td style={{ color: "var(--text-muted)", fontSize: 12 }}>
                      {new Date(tx.created_at).toLocaleString()}
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>
      <ScanQrModal open={scanOpen} onClose={() => setScanOpen(false)} />
      <ReceiveQrModal open={receiveQrOpen} onClose={() => setReceiveQrOpen(false)} />
    </AppLayout>
  );
};
