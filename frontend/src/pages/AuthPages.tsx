import React, { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { ArrowLeft, Eye, EyeOff, Lock } from "lucide-react";
import { NexoraLogo } from "../components/NexoraLogo";
import { apiRequest, ApiError } from "../services/api";
import { useAuth } from "../context/AuthContext";
import type { UserProfile } from "../types";

const authCanvasStyle: React.CSSProperties = {
  minHeight: "100vh",
  display: "flex",
  flexDirection: "column",
  alignItems: "center",
  justifyContent: "center",
  padding: "28px 20px",
  background:
    "radial-gradient(circle at 16% 10%, rgba(37,99,235,0.12), transparent 40%), radial-gradient(circle at 86% 88%, rgba(6,182,212,0.1), transparent 40%), var(--bg-canvas)",
};

const cardAccentBar: React.CSSProperties = {
  height: 4,
  borderRadius: "22px 22px 0 0",
  background: "linear-gradient(90deg, #2563eb 0%, #4f46e5 50%, #06b6d4 100%)",
  margin: "-30px -30px 24px -30px",
};

interface PasswordFieldProps {
  label: string;
  value: string;
  onChange: (value: string) => void;
  placeholder: string;
  minLength?: number;
  required?: boolean;
  labelRight?: React.ReactNode;
}

const PasswordField: React.FC<PasswordFieldProps> = ({
  label,
  value,
  onChange,
  placeholder,
  minLength,
  required = true,
  labelRight,
}) => {
  const [visible, setVisible] = useState(false);

  return (
    <div>
      {labelRight ? (
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
          <label className="field-label">{label}</label>
          {labelRight}
        </div>
      ) : (
        <label className="field-label">{label}</label>
      )}
      <div style={{ position: "relative" }}>
        <input
          className="input"
          type={visible ? "text" : "password"}
          required={required}
          minLength={minLength}
          placeholder={placeholder}
          value={value}
          onChange={(e) => onChange(e.target.value)}
          style={{ paddingRight: 40 }}
        />
        <button
          type="button"
          onClick={() => setVisible((v) => !v)}
          aria-label={visible ? `Hide ${label.toLowerCase()}` : `Show ${label.toLowerCase()}`}
          style={{
            position: "absolute",
            right: 8,
            top: "50%",
            transform: "translateY(-50%)",
            background: "transparent",
            border: "none",
            padding: 4,
            display: "grid",
            placeItems: "center",
            cursor: "pointer",
            color: "var(--text-muted)",
            borderRadius: 6,
          }}
        >
          {visible ? <EyeOff size={16} /> : <Eye size={16} />}
        </button>
      </div>
    </div>
  );
};

export const LoginPage: React.FC = () => {
  const { loginWithTokens } = useAuth();
  const navigate = useNavigate();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [totpCode, setTotpCode] = useState("");
  const [mfaNeeded, setMfaNeeded] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const submitLogin = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setLoading(true);
    try {
      const res = await apiRequest<{
        user: UserProfile;
        access_token: string;
        refresh_token: string;
      }>("/auth/login", {
        method: "POST",
        skipAuth: true,
        body: {
          email,
          password,
          totp_code: totpCode || undefined,
          device_name: "NexaPay Web",
        },
      });
      await loginWithTokens(res.access_token, res.refresh_token, res.user);
      navigate(res.user.role.includes("ADMIN") ? "/admin" : "/dashboard");
    } catch (err) {
      if (err instanceof ApiError) {
        if (err.code === "MFA_REQUIRED") setMfaNeeded(true);
        setError(err.message);
      } else {
        setError("Login failed.");
      }
    } finally {
      setLoading(false);
    }
  };

  return (
    <div style={authCanvasStyle}>
      <div style={{ width: "100%", maxWidth: 440, marginBottom: 14 }}>
        <Link
          to="/"
          style={{
            display: "inline-flex",
            alignItems: "center",
            gap: 6,
            fontSize: 13,
            fontWeight: 600,
            color: "var(--text-secondary)",
          }}
        >
          <ArrowLeft size={14} /> Back to NexaPay
        </Link>
      </div>

      <div className="card" style={{ width: "100%", maxWidth: 440, padding: 30, overflow: "hidden" }}>
        <div style={cardAccentBar} />
        <div style={{ marginBottom: 20 }}>
          <NexoraLogo size={42} subtitle="One Tap. Infinite Possibilities." />
        </div>
        <h2 style={{ margin: "0 0 4px", fontSize: 23, letterSpacing: "-0.025em" }}>Step back in</h2>
        <p style={{ margin: "0 0 20px", fontSize: 13.5, color: "var(--text-secondary)" }}>
          Sign in to manage your wallet, instant transfers, and statements.
        </p>

        {error && <div className="alert alert-error">{error}</div>}

        <form onSubmit={submitLogin} style={{ display: "flex", flexDirection: "column", gap: 15 }}>
          <div>
            <label className="field-label">Email Address</label>
            <input
              className="input"
              type="email"
              required
              placeholder="name@company.com"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
            />
          </div>
          <PasswordField
            label="Password"
            value={password}
            onChange={setPassword}
            placeholder="Enter your password"
            labelRight={
              <Link to="/auth/reset-password" style={{ fontSize: 12, color: "var(--text-accent)", fontWeight: 600, marginBottom: 6 }}>
                Forgot password?
              </Link>
            }
          />
          {mfaNeeded && (
            <div>
              <label className="field-label">Authenticator Code (2FA)</label>
              <input
                className="input mono"
                value={totpCode}
                onChange={(e) => setTotpCode(e.target.value)}
                placeholder="6-digit code"
                required
              />
            </div>
          )}
          <button className="btn btn-primary" type="submit" disabled={loading} style={{ padding: "12px 16px", marginTop: 4 }}>
            {loading ? "Signing in..." : "Sign In"}
          </button>
        </form>

        <div
          style={{
            marginTop: 22,
            paddingTop: 16,
            borderTop: "1px solid var(--border-subtle)",
            display: "flex",
            justifyContent: "space-between",
            alignItems: "center",
            fontSize: 13,
            color: "var(--text-secondary)",
          }}
        >
          <span>New to NexaPay?</span>
          <Link to="/auth/register" style={{ color: "var(--text-accent)", fontWeight: 700 }}>
            Claim Free Wallet →
          </Link>
        </div>
      </div>

      <div style={{ display: "flex", alignItems: "center", gap: 6, marginTop: 18, fontSize: 12, color: "var(--text-muted)" }}>
        <Lock size={12} /> Protected with TLS encryption & active device controls
      </div>
    </div>
  );
};

export const RegisterPage: React.FC = () => {
  const { loginWithTokens } = useAuth();
  const navigate = useNavigate();
  const [fullName, setFullName] = useState("");
  const [email, setEmail] = useState("");
  const [phone, setPhone] = useState("");
  const [password, setPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [currency, setCurrency] = useState("INR");
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const passwordsMismatch = confirmPassword.length > 0 && password !== confirmPassword;

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    if (password !== confirmPassword) {
      setError("Passwords do not match. Please re-enter the same password.");
      return;
    }
    setLoading(true);
    try {
      const res = await apiRequest<{
        user: UserProfile;
        access_token: string;
        refresh_token: string;
        dev_verification_otps?: { email_otp: string; phone_otp: string };
      }>("/auth/register", {
        method: "POST",
        skipAuth: true,
        body: { full_name: fullName, email, phone, password, currency },
      });
      if (res.dev_verification_otps) {
        sessionStorage.setItem("nexora_dev_otps", JSON.stringify(res.dev_verification_otps));
      }
      await loginWithTokens(res.access_token, res.refresh_token, res.user);
      navigate("/dashboard");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Registration failed.");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div style={authCanvasStyle}>
      <div style={{ width: "100%", maxWidth: 490, marginBottom: 14 }}>
        <Link
          to="/"
          style={{
            display: "inline-flex",
            alignItems: "center",
            gap: 6,
            fontSize: 13,
            fontWeight: 600,
            color: "var(--text-secondary)",
          }}
        >
          <ArrowLeft size={14} /> Back to NexaPay
        </Link>
      </div>

      <div className="card" style={{ width: "100%", maxWidth: 490, padding: 30, overflow: "hidden" }}>
        <div style={cardAccentBar} />
        <div style={{ marginBottom: 18 }}>
          <NexoraLogo size={40} subtitle="A smarter payment experience." />
        </div>
        <h2 style={{ margin: "0 0 6px", fontSize: 23, letterSpacing: "-0.025em" }}>Claim your free wallet</h2>
        <p style={{ margin: "0 0 20px", fontSize: 13.5, color: "var(--text-secondary)" }}>
          Start sending at ₹0 fee and managing multi-currency pockets in under a minute.
        </p>
        {error && <div className="alert alert-error">{error}</div>}
        <form onSubmit={submit} style={{ display: "flex", flexDirection: "column", gap: 13 }}>
          <div>
            <label className="field-label">Full Name</label>
            <input
              className="input"
              required
              placeholder="Alex Mercer"
              value={fullName}
              onChange={(e) => setFullName(e.target.value)}
            />
          </div>
          <div className="grid-2">
            <div>
              <label className="field-label">Email Address</label>
              <input
                className="input"
                type="email"
                required
                placeholder="name@company.com"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
              />
            </div>
            <div>
              <label className="field-label">Mobile Number</label>
              <input
                className="input"
                required
                value={phone}
                onChange={(e) => setPhone(e.target.value)}
                placeholder="+919876543210"
              />
            </div>
          </div>
          <PasswordField
            label="Password (8+ characters)"
            value={password}
            onChange={setPassword}
            placeholder="Create a strong password"
            minLength={8}
          />
          <PasswordField
            label="Re-enter Password"
            value={confirmPassword}
            onChange={setConfirmPassword}
            placeholder="Re-enter your password"
            minLength={8}
          />
          {passwordsMismatch && (
            <div style={{ fontSize: 12, color: "var(--color-danger)", fontWeight: 600, marginTop: -4 }}>
              Passwords do not match yet.
            </div>
          )}
          <div>
            <label className="field-label">Primary Currency</label>
            <select className="select" value={currency} onChange={(e) => setCurrency(e.target.value)}>
              <option value="INR">INR (₹) — Indian Rupee</option>
              <option value="USD">USD ($) — US Dollar</option>
              <option value="EUR">EUR (€) — Euro</option>
              <option value="GBP">GBP (£) — British Pound</option>
              <option value="SGD">SGD (S$) — Singapore Dollar</option>
              <option value="AED">AED (د.إ) — UAE Dirham</option>
              <option value="JPY">JPY (¥) — Japanese Yen</option>
            </select>
          </div>
          <button
            className="btn btn-primary"
            type="submit"
            disabled={loading || passwordsMismatch}
            style={{ padding: "12px 16px", marginTop: 6 }}
          >
            {loading ? "Creating Wallet..." : "Create Free Wallet"}
          </button>
        </form>
        <div
          style={{
            marginTop: 20,
            paddingTop: 16,
            borderTop: "1px solid var(--border-subtle)",
            display: "flex",
            justifyContent: "space-between",
            fontSize: 13,
            color: "var(--text-secondary)",
          }}
        >
          <span>Already have a wallet?</span>
          <Link to="/auth/login" style={{ color: "var(--text-accent)", fontWeight: 700 }}>
            Sign In →
          </Link>
        </div>
      </div>

      <div style={{ display: "flex", alignItems: "center", gap: 6, marginTop: 18, fontSize: 12, color: "var(--text-muted)" }}>
        <Lock size={12} /> Zero setup cost · Cancel or freeze anytime
      </div>
    </div>
  );
};

export const ResetPasswordPage: React.FC = () => {
  const [email, setEmail] = useState("");
  const [token, setToken] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);

  const requestReset = async (e: React.FormEvent) => {
    e.preventDefault();
    setErr(null);
    try {
      const res = await apiRequest<{ status: string; dev_reset_token?: string }>("/auth/password-reset/request", {
        method: "POST",
        skipAuth: true,
        body: { email },
      });
      if (res.dev_reset_token) setToken(res.dev_reset_token);
      setMsg("Verification reset token issued. Complete Step 2 below to set your new password.");
    } catch (e2) {
      setErr(e2 instanceof ApiError ? e2.message : "Reset request failed.");
    }
  };

  const confirmReset = async (e: React.FormEvent) => {
    e.preventDefault();
    setErr(null);
    try {
      await apiRequest("/auth/password-reset/confirm", {
        method: "POST",
        skipAuth: true,
        body: { email, reset_token: token, new_password: newPassword },
      });
      setMsg("Password updated and active sessions refreshed. You can now sign in.");
    } catch (e2) {
      setErr(e2 instanceof ApiError ? e2.message : "Reset confirmation failed.");
    }
  };

  return (
    <div style={authCanvasStyle}>
      <div style={{ width: "100%", maxWidth: 460, marginBottom: 14 }}>
        <Link
          to="/auth/login"
          style={{
            display: "inline-flex",
            alignItems: "center",
            gap: 6,
            fontSize: 13,
            fontWeight: 600,
            color: "var(--text-secondary)",
          }}
        >
          <ArrowLeft size={14} /> Back to Sign In
        </Link>
      </div>

      <div className="card" style={{ width: "100%", maxWidth: 460, padding: 30, overflow: "hidden" }}>
        <div style={cardAccentBar} />
        <div style={{ marginBottom: 18 }}>
          <NexoraLogo size={38} subtitle="Account Recovery" />
        </div>
        <h2 style={{ margin: "0 0 6px", fontSize: 22, letterSpacing: "-0.025em" }}>Reset your password</h2>
        <p style={{ margin: "0 0 18px", fontSize: 13.5, color: "var(--text-secondary)" }}>
          Request a one-time recovery token and set a new password to secure your account.
        </p>
        {msg && <div className="alert alert-success">{msg}</div>}
        {err && <div className="alert alert-error">{err}</div>}
        <form onSubmit={requestReset} style={{ display: "flex", gap: 8, marginBottom: 16 }}>
          <input
            className="input"
            type="email"
            required
            placeholder="Registered email address"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
          />
          <button className="btn btn-secondary" type="submit" style={{ whiteSpace: "nowrap" }}>
            Send Token
          </button>
        </form>
        <form onSubmit={confirmReset} style={{ display: "flex", flexDirection: "column", gap: 12 }}>
          <div>
            <label className="field-label">Recovery Token</label>
            <input
              className="input mono"
              required
              placeholder="Paste recovery token"
              value={token}
              onChange={(e) => setToken(e.target.value)}
            />
          </div>
          <PasswordField
            label="New Password (8+ characters)"
            value={newPassword}
            onChange={setNewPassword}
            placeholder="Enter new password"
            minLength={8}
          />
          <button className="btn btn-primary" type="submit" style={{ marginTop: 4 }}>
            Confirm New Password
          </button>
        </form>
      </div>
    </div>
  );
};
