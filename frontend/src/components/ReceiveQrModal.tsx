import React, { useState } from "react";
import { Check, Copy, QrCode, X } from "lucide-react";
import { QrCodeBox } from "./QrCodeBox";
import { useAuth } from "../context/AuthContext";
import { CURRENCY_CODES, stepForCurrency } from "../utils/currency";

interface ReceiveQrModalProps {
  open: boolean;
  onClose: () => void;
}

export const ReceiveQrModal: React.FC<ReceiveQrModalProps> = ({ open, onClose }) => {
  const { user, wallets } = useAuth();
  const [currency, setCurrency] = useState(wallets[0]?.currency || "INR");
  const [amount, setAmount] = useState("");
  const [copied, setCopied] = useState<string | null>(null);

  if (!open || !user) return null;

  const handleLabel = user.pay_handle ? `@${user.pay_handle}` : user.email;
  const params = new URLSearchParams({
    to: user.pay_handle || user.email,
    cu: currency,
  });
  if (amount.trim() && Number(amount) > 0) {
    params.set("am", amount.trim());
  }
  const qrPayload = `nxpay://user?${params.toString()}`;
  const shareUrl = `${window.location.origin}/send?${params.toString()}`;

  const copyText = (key: string, text: string) => {
    void navigator.clipboard?.writeText(text);
    setCopied(key);
    window.setTimeout(() => setCopied(null), 1800);
  };

  return (
    <div className="modal-backdrop">
      <div className="modal-card" style={{ maxWidth: 440 }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 14 }}>
          <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
            <QrCode size={20} color="#2563eb" />
            <div>
              <h3 style={{ margin: 0, fontSize: 17 }}>My NexaPay Receive QR</h3>
              <div style={{ fontSize: 12, color: "var(--text-muted)" }}>
                Anyone can scan or enter <span className="mono">{handleLabel}</span> to pay you instantly
              </div>
            </div>
          </div>
          <button type="button" className="btn btn-secondary" style={{ padding: 6 }} onClick={onClose} aria-label="Close Receive QR">
            <X size={16} />
          </button>
        </div>

        <div
          className="surface-inset"
          style={{
            padding: 18,
            display: "flex",
            flexDirection: "column",
            alignItems: "center",
            gap: 10,
            marginBottom: 14,
            background: "linear-gradient(180deg, #ffffff 0%, #f8fafc 100%)",
          }}
        >
          <div style={{ fontWeight: 700, fontSize: 15 }}>{user.full_name}</div>
          <span className="badge badge-info mono" style={{ fontSize: 12 }}>{handleLabel}</span>
          <QrCodeBox
            value={qrPayload}
            size={188}
            caption={amount.trim() ? `Request ${currency} ${amount.trim()}` : `Pay ${handleLabel}`}
            allowDownload
            downloadName={`nexapay-${user.pay_handle || "receive"}.png`}
          />
          <div className="mono" style={{ fontSize: 11, color: "var(--text-muted)", wordBreak: "break-all", textAlign: "center" }}>
            {qrPayload}
          </div>
        </div>

        <div className="grid-2" style={{ gap: 10, marginBottom: 14 }}>
          <div>
            <label className="field-label">Receive Currency</label>
            <select className="select" value={currency} onChange={(e) => setCurrency(e.target.value)}>
              {CURRENCY_CODES.map((c) => (
                <option key={c} value={c}>{c}</option>
              ))}
            </select>
          </div>
          <div>
            <label className="field-label">Optional Fixed Amount</label>
            <input
              className="input tabular"
              type="number"
              step={stepForCurrency(currency)}
              min="0"
              placeholder="Open amount"
              value={amount}
              onChange={(e) => setAmount(e.target.value)}
            />
          </div>
        </div>

        <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
          <button type="button" className="btn btn-secondary" style={{ flex: 1 }} onClick={() => copyText("handle", handleLabel)}>
            {copied === "handle" ? <Check size={14} /> : <Copy size={14} />} {copied === "handle" ? "Copied!" : `Copy ${handleLabel}`}
          </button>
          <button type="button" className="btn btn-primary" style={{ flex: 1 }} onClick={() => copyText("link", shareUrl)}>
            {copied === "link" ? <Check size={14} /> : <Copy size={14} />} {copied === "link" ? "Link Copied!" : "Share Pay Link"}
          </button>
        </div>
      </div>
    </div>
  );
};
