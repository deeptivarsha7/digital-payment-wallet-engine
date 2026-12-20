import React, { useState } from "react";
import { KeyRound, ShieldCheck, X } from "lucide-react";
import { useAuth } from "../context/AuthContext";
import { apiRequest, ApiError } from "../services/api";

interface StepUpModalProps {
  open: boolean;
  reasonCodes: string[];
  onClose: () => void;
  onVerified: (stepUpToken: string) => void;
  onPinSubmitted?: (pin: string) => void;
}

export const StepUpModal: React.FC<StepUpModalProps> = ({
  open,
  reasonCodes,
  onClose,
  onVerified,
  onPinSubmitted,
}) => {
  const { user } = useAuth();
  const [pin, setPin] = useState("");
  const [password, setPassword] = useState("");
  const [totpCode, setTotpCode] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  if (!open) return null;

  const isPinChallenge = reasonCodes.includes("TRANSACTION_PIN_REQUIRED") && Boolean(onPinSubmitted);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);

    if (isPinChallenge && onPinSubmitted) {
      if (!/^\d{4,6}$/.test(pin.trim())) {
        setError("Enter your 4 to 6 digit Wallet Transaction PIN.");
        return;
      }
      const submitted = pin.trim();
      setPin("");
      onPinSubmitted(submitted);
      return;
    }

    setSubmitting(true);
    try {
      const payload = user?.mfa_enabled
        ? { totp_code: totpCode.trim() }
        : pin.trim()
          ? { pin: pin.trim() }
          : { password };
      const res = await apiRequest<{ step_up_token: string }>("/auth/step-up", {
        method: "POST",
        body: payload,
      });
      setPin("");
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
            {isPinChallenge ? <KeyRound size={22} color="#2563eb" /> : <ShieldCheck size={22} color="#b45309" />}
            <h3 style={{ margin: 0, fontSize: 17 }}>
              {isPinChallenge ? "Enter Wallet Transaction PIN" : "Step-Up Authentication Required"}
            </h3>
          </div>
          <button type="button" className="btn btn-secondary" style={{ padding: 6 }} onClick={onClose} aria-label="Close Verification Modal">
            <X size={16} />
          </button>
        </div>
        <p style={{ fontSize: 13.5, color: "var(--text-secondary)", marginTop: 0 }}>
          {isPinChallenge
            ? "Your Wallet PIN guard is active for outgoing payments. Enter your 4-6 digit PIN to authorize."
            : "NexaPay Risk Engine challenged this high-value, unfreeze, or new-recipient operation:"}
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
          {isPinChallenge ? (
            <div>
              <label className="field-label">Wallet Transaction PIN (4-6 digits)</label>
              <input
                type="password"
                inputMode="numeric"
                pattern="\d{4,6}"
                maxLength={6}
                autoFocus
                className="input mono"
                value={pin}
                onChange={(e) => setPin(e.target.value.replace(/\D/g, "").slice(0, 6))}
                placeholder="••••••"
              />
            </div>
          ) : user?.mfa_enabled ? (
            <div>
              <label className="field-label">Authenticator TOTP Code (6 digits)</label>
              <input
                type="text"
                inputMode="numeric"
                autoFocus
                className="input mono"
                value={totpCode}
                onChange={(e) => setTotpCode(e.target.value)}
                placeholder="6-digit authenticator code"
              />
            </div>
          ) : (
            <>
              {user?.has_transaction_pin && (
                <div>
                  <label className="field-label">Quick Transaction PIN (4-6 digits)</label>
                  <input
                    type="password"
                    inputMode="numeric"
                    maxLength={6}
                    className="input mono"
                    value={pin}
                    onChange={(e) => setPin(e.target.value.replace(/\D/g, "").slice(0, 6))}
                    placeholder="Enter Transaction PIN (or password below)"
                  />
                </div>
              )}
              <div>
                <label className="field-label">Confirm Account Password</label>
                <input
                  type="password"
                  className="input"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  placeholder="Enter password (or TOTP/PIN)"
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
            </>
          )}
          <div style={{ display: "flex", justifyContent: "flex-end", gap: 10, marginTop: 6 }}>
            <button type="button" className="btn btn-secondary" onClick={onClose}>
              Cancel
            </button>
            <button type="submit" className="btn btn-primary" disabled={submitting}>
              {submitting ? "Verifying..." : isPinChallenge ? "Confirm & Pay" : "Authorize & Retry Payment"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
};
