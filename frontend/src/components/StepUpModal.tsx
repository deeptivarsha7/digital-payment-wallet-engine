import React, { useState } from "react";
import { ShieldCheck, X } from "lucide-react";
import { apiRequest, ApiError } from "../services/api";

interface StepUpModalProps {
  open: boolean;
  reasonCodes: string[];
  onClose: () => void;
  onVerified: (stepUpToken: string) => void;
}

export const StepUpModal: React.FC<StepUpModalProps> = ({ open, reasonCodes, onClose, onVerified }) => {
  const [password, setPassword] = useState("");
  const [totpCode, setTotpCode] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  if (!open) return null;

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setSubmitting(true);
    try {
      const res = await apiRequest<{ step_up_token: string }>("/auth/step-up", {
        method: "POST",
        body: totpCode ? { totp_code: totpCode } : { password },
      });
      setPassword("");
      setTotpCode("");
      onVerified(res.step_up_token);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Verification failed.");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="modal-backdrop">
      <div className="modal-card">
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 14 }}>
          <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
            <ShieldCheck size={22} color="#b45309" />
            <h3 style={{ margin: 0, fontSize: 17 }}>Step-Up Authentication Required</h3>
          </div>
          <button className="btn btn-secondary" style={{ padding: 6 }} onClick={onClose}>
            <X size={16} />
          </button>
        </div>
        <p style={{ fontSize: 13.5, color: "var(--text-secondary)", marginTop: 0 }}>
          NexaPay Risk Engine challenged this high-value or new-recipient operation:
        </p>
        <div style={{ display: "flex", flexWrap: "wrap", gap: 6, marginBottom: 16 }}>
          {reasonCodes.map((c) => (
            <span key={c} className="badge badge-warning mono">
              {c}
            </span>
          ))}
        </div>
        {error && <div className="alert alert-error">{error}</div>}
        <form onSubmit={handleSubmit} style={{ display: "flex", flexDirection: "column", gap: 12 }}>
          <div>
            <label className="field-label">Confirm Account Password</label>
            <input
              type="password"
              className="input"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="Enter password (or use TOTP below)"
            />
          </div>
          <div>
            <label className="field-label">Or TOTP MFA Code (if enabled)</label>
            <input
              type="text"
              className="input mono"
              value={totpCode}
              onChange={(e) => setTotpCode(e.target.value)}
              placeholder="6-digit authenticator code"
            />
          </div>
          <div style={{ display: "flex", justifyContent: "flex-end", gap: 10, marginTop: 6 }}>
            <button type="button" className="btn btn-secondary" onClick={onClose}>
              Cancel
            </button>
            <button type="submit" className="btn btn-primary" disabled={submitting}>
              {submitting ? "Verifying..." : "Authorize & Retry Payment"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
};
