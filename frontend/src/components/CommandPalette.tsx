import React, { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { ArrowRight, Search, X } from "lucide-react";
import { apiRequest } from "../services/api";
import type { TransactionItem } from "../types";

interface QuickAction {
  label: string;
  subtitle: string;
  path: string;
  keywords: string;
}

const QUICK_ACTIONS: QuickAction[] = [
  { label: "Dashboard Overview", subtitle: "Portfolio balance & cashflow trends", path: "/dashboard", keywords: "home overview portfolio cashflow" },
  { label: "Currency Exchange (FX)", subtitle: "Convert across 8 currencies at mid-market rates", path: "/exchange", keywords: "fx swap convert currency usd inr eur gbp" },
  { label: "Send Money", subtitle: "Transfer via @handle, phone, email, or QR scan", path: "/send", keywords: "transfer p2p send beneficiary pay handle phone" },
  { label: "Request Money & Split Bills", subtitle: "Split shared expenses or request multi-currency funds", path: "/requests", keywords: "request split bill group remind" },
  { label: "Add Money", subtitle: "Deposit via linked bank account, card, or UPI", path: "/add-money", keywords: "deposit fund topup bank card" },
  { label: "Wallets & Limits", subtitle: "Create multi-currency vaults, freeze wallet, set limits", path: "/wallets", keywords: "wallet freeze limit unfreeze currency" },
  { label: "Merchants & QR Checkout", subtitle: "Scan/pay QR payment links & manage stores", path: "/merchants", keywords: "qr merchant checkout link settle" },
  { label: "Withdraw to Bank", subtitle: "Payout funds with reserved hold tracking", path: "/withdraw", keywords: "withdraw bank payout hold" },
  { label: "Activity & Statements", subtitle: "Download CSV / JSON / official PDF statements", path: "/transactions", keywords: "transactions statements pdf csv history" },
  { label: "Help & Support Desk", subtitle: "Open support cases and track resolutions", path: "/support", keywords: "support help ticket issue contact" },
  { label: "Security, PIN & 2FA", subtitle: "Set Transaction PIN, TOTP QR & revoke active devices", path: "/security", keywords: "pin mfa totp 2fa password devices session" },
];

export const CommandPalette: React.FC<{ open: boolean; onClose: () => void }> = ({ open, onClose }) => {
  const navigate = useNavigate();
  const [query, setQuery] = useState("");
  const [txMatches, setTxMatches] = useState<TransactionItem[]>([]);

  useEffect(() => {
    if (!open) {
      setQuery("");
      setTxMatches([]);
      return;
    }
    const clean = query.trim();
    if (clean.length < 2) {
      setTxMatches([]);
      return;
    }
    const handle = window.setTimeout(() => {
      apiRequest<{ items: TransactionItem[] }>(`/transactions?q=${encodeURIComponent(clean)}&limit=5`)
        .then((res) => setTxMatches(res.items))
        .catch(() => setTxMatches([]));
    }, 180);
    return () => window.clearTimeout(handle);
  }, [query, open]);

  if (!open) return null;

  const qLower = query.trim().toLowerCase();
  const filteredActions = QUICK_ACTIONS.filter(
    (a) =>
      !qLower ||
      a.label.toLowerCase().includes(qLower) ||
      a.subtitle.toLowerCase().includes(qLower) ||
      a.keywords.includes(qLower)
  ).slice(0, 6);

  const go = (path: string) => {
    onClose();
    navigate(path);
  };

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div
        className="modal-card"
        style={{ padding: 0, overflow: "hidden", maxWidth: 560 }}
        onClick={(e) => e.stopPropagation()}
      >
        <div
          style={{
            display: "flex",
            alignItems: "center",
            gap: 10,
            padding: "14px 16px",
            borderBottom: "1px solid var(--border-subtle)",
          }}
        >
          <Search size={17} color="#64748b" />
          <input
            autoFocus
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Jump to action or search TXN reference..."
            style={{
              flex: 1,
              border: "none",
              outline: "none",
              fontSize: 14.5,
              color: "var(--text-primary)",
              background: "transparent",
            }}
          />
          <button
            type="button"
            onClick={onClose}
            style={{ border: "none", background: "transparent", color: "#64748b", cursor: "pointer" }}
            aria-label="Close quick search"
          >
            <X size={17} />
          </button>
        </div>

        <div style={{ maxHeight: 390, overflowY: "auto", padding: 12 }}>
          <div style={{ fontSize: 10.5, fontWeight: 700, color: "var(--text-muted)", padding: "4px 8px 8px", textTransform: "uppercase", letterSpacing: "0.08em" }}>
            Quick Actions
          </div>
          <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
            {filteredActions.map((act) => (
              <button
                key={act.path}
                type="button"
                onClick={() => go(act.path)}
                style={{
                  display: "flex",
                  justifyContent: "space-between",
                  alignItems: "center",
                  padding: "10px 12px",
                  borderRadius: 10,
                  border: "1px solid transparent",
                  background: "var(--bg-subtle)",
                  cursor: "pointer",
                  textAlign: "left",
                }}
              >
                <div>
                  <div style={{ fontSize: 13.5, fontWeight: 600, color: "var(--text-primary)" }}>{act.label}</div>
                  <div style={{ fontSize: 12, color: "var(--text-muted)" }}>{act.subtitle}</div>
                </div>
                <ArrowRight size={14} color="#64748b" />
              </button>
            ))}
          </div>

          {txMatches.length > 0 && (
            <>
              <div style={{ fontSize: 10.5, fontWeight: 700, color: "var(--text-muted)", padding: "14px 8px 8px", textTransform: "uppercase", letterSpacing: "0.08em" }}>
                Matching Transactions
              </div>
              <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
                {txMatches.map((tx) => (
                  <button
                    key={tx.id}
                    type="button"
                    onClick={() => go(`/transactions/${tx.id}`)}
                    style={{
                      display: "flex",
                      justifyContent: "space-between",
                      alignItems: "center",
                      padding: "9px 12px",
                      borderRadius: 10,
                      border: "1px solid var(--border-subtle)",
                      background: "#ffffff",
                      cursor: "pointer",
                      textAlign: "left",
                    }}
                  >
                    <div>
                      <div className="mono" style={{ fontSize: 12.5, fontWeight: 700, color: "var(--text-accent)" }}>
                        {tx.reference}
                      </div>
                      <div style={{ fontSize: 12, color: "var(--text-secondary)" }}>
                        {tx.tx_type} · {tx.description || "-"}
                      </div>
                    </div>
                    <span className="tabular" style={{ fontWeight: 700, fontSize: 13 }}>
                      {tx.amount_formatted}
                    </span>
                  </button>
                ))}
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
};
