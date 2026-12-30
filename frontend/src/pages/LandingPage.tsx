import React from "react";
import { Link } from "react-router-dom";
import {
  ArrowRight,
  Building2,
  CalendarClock,
  CheckCircle2,
  CreditCard,
  FileText,
  Globe,
  Lock,
  ShieldCheck,
  Smartphone,
  Sparkles,
  Zap,
} from "lucide-react";
import { NexoraLogo } from "../components/NexoraLogo";
import { useAuth } from "../context/AuthContext";

export const LandingPage: React.FC = () => {
  const { user } = useAuth();

  return (
    <div style={{ minHeight: "100vh", background: "var(--bg-canvas)" }}>
      {/* Executive Glassmorphic Navbar */}
      <header
        style={{
          borderBottom: "1px solid var(--border-subtle)",
          background: "rgba(255, 255, 255, 0.9)",
          backdropFilter: "blur(18px)",
          position: "sticky",
          top: 0,
          zIndex: 30,
        }}
      >
        <div className="landing-header-inner">
          <NexoraLogo size={40} subtitle="A smarter payment experience." />

          <nav className="landing-nav">
            <a href="#features">Features</a>
            <a href="#how-it-works">How It Works</a>
            <a href="#security">Security</a>
          </nav>

          <div style={{ display: "flex", gap: 10, alignItems: "center" }}>
            {user ? (
              <Link to="/dashboard" className="btn btn-primary" style={{ borderRadius: 999, padding: "10px 22px" }}>
                Open Dashboard <ArrowRight size={15} />
              </Link>
            ) : (
              <>
                <Link to="/auth/login" className="btn btn-secondary" style={{ borderRadius: 999, padding: "9px 18px" }}>
                  Sign In
                </Link>
                <Link to="/auth/register" className="btn btn-primary" style={{ borderRadius: 999, padding: "10px 22px" }}>
                  Claim Free Wallet <ArrowRight size={15} />
                </Link>
              </>
            )}
          </div>
        </div>
      </header>

      <div className="landing-container">
        {/* Flagship Hero Section */}
        <section className="card card-hero landing-hero">
          {/* Ambient Static Studio Lighting & Fine Grid */}
          <div
            aria-hidden="true"
            style={{
              position: "absolute",
              inset: 0,
              backgroundImage:
                "linear-gradient(rgba(255,255,255,0.035) 1px, transparent 1px), linear-gradient(90deg, rgba(255,255,255,0.035) 1px, transparent 1px)",
              backgroundSize: "40px 40px",
              maskImage: "radial-gradient(ellipse at 72% 45%, black 18%, transparent 78%)",
              pointerEvents: "none",
            }}
          />
          <div
            aria-hidden="true"
            style={{
              position: "absolute",
              width: 460,
              height: 460,
              borderRadius: "50%",
              background: "radial-gradient(circle, rgba(167, 139, 250, 0.24), transparent 68%)",
              top: -160,
              right: 40,
              pointerEvents: "none",
            }}
          />
          <div
            aria-hidden="true"
            style={{
              position: "absolute",
              width: 320,
              height: 320,
              borderRadius: "50%",
              background: "radial-gradient(circle, rgba(201, 162, 94, 0.18), transparent 68%)",
              bottom: -130,
              left: "36%",
              pointerEvents: "none",
            }}
          />

          <div style={{ position: "relative", zIndex: 2 }}>
            <div
              style={{
                display: "inline-flex",
                alignItems: "center",
                gap: 8,
                padding: "6px 14px",
                borderRadius: 999,
                background: "rgba(255,255,255,0.09)",
                border: "1px solid rgba(196, 181, 253, 0.34)",
                fontSize: 12,
                fontWeight: 600,
                color: "#ede9fe",
                marginBottom: 22,
              }}
            >
              <Sparkles size={14} color="#e8d09e" />
              Next-Generation Digital Wallet
            </div>

            <h1
              style={{
                fontSize: "clamp(38px, 4.8vw, 58px)",
                lineHeight: 1.03,
                margin: "0 0 18px",
                letterSpacing: "-0.04em",
                color: "#ffffff",
              }}
            >
              One Tap. <span className="nx-gradient-text">Infinite Possibilities.</span>
            </h1>

            <p style={{ fontSize: 17, color: "#cbd5e1", lineHeight: 1.66, marginBottom: 30, maxWidth: 530 }}>
              Move money in seconds, hold 8 currencies in one sleek vault, breeze through merchant QR checkouts, and stay
              effortlessly in control—with zero peer transfer fees.
            </p>

            <div style={{ display: "flex", flexWrap: "wrap", gap: 12, marginBottom: 34 }}>
              <Link
                to={user ? "/dashboard" : "/auth/register"}
                className="btn btn-primary"
                style={{ padding: "14px 28px", fontSize: 15, borderRadius: 12 }}
              >
                {user ? "Open Your Wallet" : "Create Free Wallet"} <ArrowRight size={16} />
              </Link>
              {!user && (
                <Link
                  to="/auth/login"
                  className="btn btn-secondary"
                  style={{ padding: "14px 24px", fontSize: 15, borderRadius: 12 }}
                >
                  Sign In
                </Link>
              )}
            </div>

            <div
              style={{
                display: "flex",
                justifyContent: "space-between",
                alignItems: "flex-start",
                flexWrap: "wrap",
                gap: "18px 28px",
                maxWidth: 530,
                paddingTop: 22,
                borderTop: "1px solid rgba(255,255,255,0.14)",
              }}
            >
              <div>
                <div className="tabular" style={{ fontSize: 24, fontWeight: 800, color: "#ffffff" }}>
                  ₹0 Fee
                </div>
                <div style={{ fontSize: 12, color: "#94a3b8", marginTop: 2 }}>Instant peer transfers</div>
              </div>
              <div>
                <div className="tabular" style={{ fontSize: 24, fontWeight: 800, color: "#6ee7b7" }}>
                  8 Currencies
                </div>
                <div style={{ fontSize: 12, color: "#94a3b8", marginTop: 2 }}>INR, USD, EUR, GBP & more</div>
              </div>
              <div>
                <div className="tabular" style={{ fontSize: 24, fontWeight: 800, color: "#e8d09e" }}>
                  1-Tap Guard
                </div>
                <div style={{ fontSize: 12, color: "#94a3b8", marginTop: 2 }}>Instant freeze & 2FA shield</div>
              </div>
            </div>
          </div>

          {/* Purely Visual Constant (Non-Interactive & Static) Showcase Artwork */}
          <div
            aria-hidden="true"
            style={{
              position: "relative",
              zIndex: 2,
              pointerEvents: "none",
              userSelect: "none",
              display: "flex",
              flexDirection: "column",
              gap: 16,
              padding: "8px 2px",
            }}
          >
            {/* Constant Brushed-Metal NexaPay Platinum Card */}
            <div className="nx-platinum-card">
              {/* Subtle Precision Guilloche Corner Arc */}
              <svg
                width="160"
                height="160"
                viewBox="0 0 160 160"
                fill="none"
                style={{ position: "absolute", right: -24, bottom: -28, opacity: 0.14 }}
              >
                <circle cx="80" cy="80" r="68" stroke="#FFFFFF" strokeWidth="1" />
                <circle cx="80" cy="80" r="52" stroke="#E8D09E" strokeWidth="1" />
                <circle cx="80" cy="80" r="36" stroke="#A78BFA" strokeWidth="1" />
              </svg>

              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 26, position: "relative" }}>
                <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
                  {/* Gold EMV Chip */}
                  <svg width="38" height="28" viewBox="0 0 36 26" fill="none">
                    <rect x="1" y="1" width="34" height="24" rx="5" fill="#E8D09E" fillOpacity="0.96" stroke="#C9A25E" />
                    <path d="M12 1V25M24 1V25M1 9H12M24 9H35M1 17H12M24 17H35" stroke="#78531E" strokeOpacity="0.45" />
                  </svg>
                  {/* Contactless Wave */}
                  <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="rgba(255,255,255,0.82)" strokeWidth="2" strokeLinecap="round">
                    <path d="M8.5 16.5a5 5 0 0 1 0-9" />
                    <path d="M12 19a9 9 0 0 1 0-14" />
                    <path d="M15.5 21.5a13 13 0 0 1 0-19" />
                  </svg>
                </div>
                <span
                  style={{
                    fontSize: 10.5,
                    fontWeight: 800,
                    letterSpacing: "0.18em",
                    color: "#e8d09e",
                    padding: "4px 11px",
                    borderRadius: 999,
                    background: "rgba(232, 208, 158, 0.12)",
                    border: "1px solid rgba(232, 208, 158, 0.32)",
                  }}
                >
                  NEXAPAY PLATINUM
                </span>
              </div>

              <div style={{ fontSize: 11, color: "#c4b5fd", letterSpacing: "0.09em", fontWeight: 600, marginBottom: 4, position: "relative" }}>
                GLOBAL MULTI-CURRENCY VAULT
              </div>
              <div className="tabular" style={{ fontSize: 34, fontWeight: 800, color: "#ffffff", letterSpacing: "-0.025em", marginBottom: 20, position: "relative" }}>
                ₹1,48,500.00
              </div>

              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", position: "relative" }}>
                <div className="mono" style={{ fontSize: 13.5, letterSpacing: "0.15em", color: "#e2e8f0" }}>
                  ••••  ••••  ••••  4829
                </div>
                <div style={{ display: "flex", gap: 6 }}>
                  {["INR", "USD", "EUR", "GBP"].map((cur) => (
                    <span
                      key={cur}
                      style={{
                        fontSize: 10,
                        padding: "3px 8px",
                        borderRadius: 999,
                        background: "rgba(255,255,255,0.16)",
                        color: "#ffffff",
                        fontWeight: 700,
                      }}
                    >
                      {cur}
                    </span>
                  ))}
                </div>
              </div>
            </div>

            {/* Layered Static Glass Telemetry Artwork */}
            <div style={{ display: "grid", gridTemplateColumns: "1.2fr 1fr", gap: 12 }}>
              <div
                style={{
                  background: "rgba(255, 255, 255, 0.98)",
                  color: "#120f24",
                  borderRadius: 18,
                  padding: "16px 18px",
                  boxShadow: "0 18px 38px rgba(10, 7, 20, 0.45)",
                }}
              >
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 8 }}>
                  <span style={{ fontSize: 10.5, fontWeight: 700, color: "#6d6887", letterSpacing: "0.06em" }}>
                    INSTANT ARRIVAL
                  </span>
                  <span
                    style={{
                      fontSize: 10.5,
                      fontWeight: 700,
                      color: "#065f46",
                      background: "#ecfdf5",
                      padding: "2px 9px",
                      borderRadius: 999,
                    }}
                  >
                    Verified
                  </span>
                </div>
                <div className="tabular" style={{ fontSize: 20, fontWeight: 800, color: "#120f24", marginBottom: 2 }}>
                  +₹12,450.00
                </div>
                <div style={{ fontSize: 11.5, color: "#4c4663" }}>Zero fee · Official receipt issued</div>
              </div>

              <div
                style={{
                  background: "rgba(14, 11, 24, 0.84)",
                  backdropFilter: "blur(14px)",
                  border: "1px solid rgba(196, 181, 253, 0.28)",
                  borderRadius: 18,
                  padding: "16px 18px",
                  color: "#ffffff",
                  display: "flex",
                  flexDirection: "column",
                  justifyContent: "space-between",
                }}
              >
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                  <span style={{ fontSize: 10.5, color: "#c4b5fd", fontWeight: 700, letterSpacing: "0.06em" }}>
                    SPENDING PULSE
                  </span>
                  <span style={{ width: 7, height: 7, borderRadius: "50%", background: "#34d399" }} />
                </div>
                <svg width="100%" height="38" viewBox="0 0 140 38" fill="none">
                  <defs>
                    <linearGradient id="pulseFill" x1="0" y1="0" x2="0" y2="38" gradientUnits="userSpaceOnUse">
                      <stop offset="0%" stopColor="#A78BFA" stopOpacity="0.42" />
                      <stop offset="100%" stopColor="#A78BFA" stopOpacity="0" />
                    </linearGradient>
                  </defs>
                  <path
                    d="M4 29 C 24 27, 32 14, 52 18 C 72 22, 86 7, 108 11 C 122 14, 130 6, 136 4 L 136 37 L 4 37 Z"
                    fill="url(#pulseFill)"
                  />
                  <path
                    d="M4 29 C 24 27, 32 14, 52 18 C 72 22, 86 7, 108 11 C 122 14, 130 6, 136 4"
                    stroke="#A78BFA"
                    strokeWidth="2.6"
                    strokeLinecap="round"
                  />
                  <circle cx="136" cy="4" r="3.6" fill="#E8D09E" />
                </svg>
                <div style={{ fontSize: 11.5, color: "#6ee7b7", fontWeight: 600 }}>Protected by 2FA</div>
              </div>
            </div>
          </div>
        </section>

        {/* Capabilities Trust Ribbon */}
        <section className="card landing-ribbon">
          {[
            { icon: <Zap size={15} color="#6d28d9" />, bg: "#f5f3ff", label: "Zero-fee instant transfers" },
            { icon: <Globe size={15} color="#047857" />, bg: "#ecfdf5", label: "8 global currencies" },
            { icon: <ShieldCheck size={15} color="#b45309" />, bg: "#fffbeb", label: "1-click wallet freeze & 2FA" },
            { icon: <FileText size={15} color="#9a7432" />, bg: "#fcf7ec", label: "Verified PDF & CSV statements" },
          ].map((item) => (
            <div key={item.label} style={{ display: "flex", alignItems: "center", gap: 9, fontSize: 13.5, fontWeight: 600, color: "var(--text-primary)" }}>
              <span
                style={{
                  width: 30,
                  height: 30,
                  borderRadius: 9,
                  background: item.bg,
                  display: "grid",
                  placeItems: "center",
                }}
              >
                {item.icon}
              </span>
              {item.label}
            </div>
          ))}
        </section>

        {/* Spotlight Bento Duo */}
        <section className="grid-2" style={{ marginBottom: 48 }}>
          <div
            className="card feature-card"
            style={{
              background: "linear-gradient(135deg, #ffffff 0%, #f5f3ff 100%)",
              borderColor: "rgba(109, 40, 217, 0.18)",
              padding: 32,
              display: "flex",
              flexDirection: "column",
              justifyContent: "space-between",
              gap: 18,
            }}
          >
            <div>
              <span className="badge badge-info" style={{ marginBottom: 12 }}>BORDERLESS POCKETS</span>
              <h3 style={{ margin: "0 0 8px", fontSize: 22, letterSpacing: "-0.025em" }}>
                One wallet. <span className="nx-aurora-text">Eight global currencies.</span>
              </h3>
              <p style={{ margin: 0, fontSize: 14, color: "var(--text-secondary)", lineHeight: 1.65 }}>
                Spin up dedicated INR, USD, EUR, GBP, SGD, AED, or JPY balances in one tap—each with isolated spending caps.
              </p>
            </div>
            <div aria-hidden="true" style={{ display: "flex", flexWrap: "wrap", gap: 8, pointerEvents: "none", userSelect: "none" }}>
              {["₹ INR", "$ USD", "€ EUR", "£ GBP", "S$ SGD", "د.إ AED", "¥ JPY"].map((cur) => (
                <span
                  key={cur}
                  className="mono"
                  style={{
                    fontSize: 12,
                    fontWeight: 700,
                    padding: "6px 12px",
                    borderRadius: 999,
                    background: "#ffffff",
                    border: "1px solid rgba(109, 40, 217, 0.2)",
                    color: "#120f24",
                    boxShadow: "0 4px 10px rgba(109, 40, 217, 0.07)",
                  }}
                >
                  {cur}
                </span>
              ))}
            </div>
          </div>

          <div
            className="card card-hero feature-card"
            style={{
              padding: 32,
              display: "flex",
              justifyContent: "space-between",
              alignItems: "center",
              gap: 20,
            }}
          >
            <div style={{ maxWidth: 360 }}>
              <span className="badge badge-success" style={{ marginBottom: 12 }}>SCAN. PAY. DONE.</span>
              <h3 style={{ margin: "0 0 8px", fontSize: 22, color: "#ffffff", letterSpacing: "-0.025em" }}>
                Effortless QR checkout & instant refunds
              </h3>
              <p style={{ margin: 0, fontSize: 14, color: "#cbd5e1", lineHeight: 1.65 }}>
                Generate branded payment links, collect wallet payments live, and settle directly to your bank.
              </p>
            </div>
            {/* Decorative Constant QR Emblem Matrix SVG */}
            <div
              aria-hidden="true"
              style={{
                width: 88,
                height: 88,
                borderRadius: 20,
                background: "rgba(255,255,255,0.09)",
                border: "1px solid rgba(196, 181, 253, 0.36)",
                display: "grid",
                placeItems: "center",
                flexShrink: 0,
                pointerEvents: "none",
              }}
            >
              <svg width="46" height="46" viewBox="0 0 46 46" fill="none">
                <rect x="3" y="3" width="15" height="15" rx="3.5" stroke="#C4B5FD" strokeWidth="3" />
                <rect x="8" y="8" width="5" height="5" rx="1" fill="#E8D09E" />
                <rect x="28" y="3" width="15" height="15" rx="3.5" stroke="#C4B5FD" strokeWidth="3" />
                <rect x="33" y="8" width="5" height="5" rx="1" fill="#6EE7B7" />
                <rect x="3" y="28" width="15" height="15" rx="3.5" stroke="#C4B5FD" strokeWidth="3" />
                <rect x="8" y="33" width="5" height="5" rx="1" fill="#C4B5FD" />
                <rect x="27" y="27" width="6" height="6" rx="1.5" fill="#FFFFFF" />
                <rect x="37" y="27" width="6" height="6" rx="1.5" fill="#C4B5FD" />
                <rect x="27" y="37" width="6" height="6" rx="1.5" fill="#C4B5FD" />
                <rect x="37" y="37" width="6" height="6" rx="1.5" fill="#E8D09E" />
              </svg>
            </div>
          </div>
        </section>

        {/* Core User Features */}
        <section id="features" style={{ marginBottom: 52 }}>
          <div style={{ marginBottom: 26, maxWidth: 660 }}>
            <div
              style={{
                fontSize: 12,
                fontWeight: 700,
                color: "var(--text-accent)",
                letterSpacing: "0.09em",
                textTransform: "uppercase",
              }}
            >
              Built for Modern Money
            </div>
            <h2 style={{ margin: "6px 0 8px", fontSize: 32, letterSpacing: "-0.03em" }}>
              Designed to move as <span className="nx-aurora-text">fast as you do.</span>
            </h2>
            <p style={{ margin: 0, color: "var(--text-secondary)", fontSize: 15, lineHeight: 1.6 }}>
              No clutter, no surprise fees—just lightning-fast transfers, smart budgets, and rock-solid account control.
            </p>
          </div>

          <div className="grid-3">
            {[
              {
                icon: <Smartphone size={20} color="#ffffff" />,
                bg: "linear-gradient(135deg, #5b21b6, #7c3aed)",
                title: "Send in Seconds",
                desc: "Pay friends or family by name or email instantly, or fire off clean split-bill requests in one tap.",
              },
              {
                icon: <Globe size={20} color="#ffffff" />,
                bg: "linear-gradient(135deg, #059669, #0d9488)",
                title: "Smart Budgets That Fit",
                desc: "Categorize monthly spending effortlessly and get heads-up alerts before budgets run hot.",
              },
              {
                icon: <CreditCard size={20} color="#ffffff" />,
                bg: "linear-gradient(135deg, #9a7432, #c9a25e)",
                title: "Zero-Surprise Holds",
                desc: "Know down to the rupee what is Available vs. Held for payout—bank declines bounce back automatically.",
              },
              {
                icon: <Building2 size={20} color="#ffffff" />,
                bg: "linear-gradient(135deg, #4338ca, #6d28d9)",
                title: "Merchant QR & Refunds",
                desc: "Accept instant customer wallet payments with scannable links and handle full or partial refunds cleanly.",
              },
              {
                icon: <CalendarClock size={20} color="#ffffff" />,
                bg: "linear-gradient(135deg, #1e1638, #5b21b6)",
                title: "Bills on Autopilot",
                desc: "Automate rent, retainers, or allowances daily, weekly, or monthly—with PDF statements ready anytime.",
              },
              {
                icon: <FileText size={20} color="#ffffff" />,
                bg: "linear-gradient(135deg, #e11d48, #be123c)",
                title: "Disputes Handled Fast",
                desc: "Flag any charge straight from its receipt and watch live support review and refund updates unfold.",
              },
            ].map((f) => (
              <div key={f.title} className="card feature-card">
                <div
                  style={{
                    width: 46,
                    height: 46,
                    borderRadius: 14,
                    background: f.bg,
                    display: "grid",
                    placeItems: "center",
                    marginBottom: 16,
                    boxShadow: "0 10px 20px rgba(15, 23, 42, 0.14), inset 0 1px 0 rgba(255,255,255,0.3)",
                  }}
                >
                  {f.icon}
                </div>
                <h3 style={{ margin: "0 0 8px", fontSize: 17.5 }}>{f.title}</h3>
                <p style={{ margin: 0, fontSize: 13.5, color: "var(--text-secondary)", lineHeight: 1.65 }}>{f.desc}</p>
              </div>
            ))}
          </div>
        </section>

        {/* How NexaPay Works */}
        <section id="how-it-works" style={{ marginBottom: 52 }}>
          <div style={{ marginBottom: 22 }}>
            <div style={{ fontSize: 12, fontWeight: 700, color: "var(--text-accent)", letterSpacing: "0.09em", textTransform: "uppercase" }}>
              Zero Learning Curve
            </div>
            <h2 style={{ margin: "6px 0 0", fontSize: 30, letterSpacing: "-0.025em" }}>
              Three taps from signup to settled
            </h2>
          </div>

          <div className="grid-3">
            {[
              {
                step: "01",
                title: "Open Your Free Wallet",
                desc: "Choose your primary currency and create your protected NexaPay account in under a minute.",
              },
              {
                step: "02",
                title: "Fund, Send & Scan",
                desc: "Top up via bank, card, or UPI, pay merchants by QR link, and transfer to anyone at ₹0 fee.",
              },
              {
                step: "03",
                title: "Stay Effortlessly In Control",
                desc: "Enable authenticator 2FA, customize daily limits, and lock or export PDF statements anytime.",
              },
            ].map((item) => (
              <div key={item.step} className="card feature-card" style={{ borderTop: "3px solid rgba(109, 40, 217, 0.28)" }}>
                <div
                  className="mono"
                  style={{
                    fontSize: 12,
                    fontWeight: 800,
                    color: "#ffffff",
                    background: "linear-gradient(135deg, #5b21b6, #7c3aed)",
                    display: "inline-block",
                    padding: "4px 12px",
                    borderRadius: 999,
                    marginBottom: 14,
                  }}
                >
                  STEP {item.step}
                </div>
                <h3 style={{ margin: "0 0 8px", fontSize: 17.5 }}>{item.title}</h3>
                <p style={{ margin: 0, fontSize: 13.5, color: "var(--text-secondary)", lineHeight: 1.65 }}>{item.desc}</p>
              </div>
            ))}
          </div>
        </section>

        {/* Security Without Compromise */}
        <section id="security" style={{ marginBottom: 42 }}>
          <div style={{ marginBottom: 22 }}>
            <div style={{ fontSize: 12, fontWeight: 700, color: "var(--text-accent)", letterSpacing: "0.09em", textTransform: "uppercase" }}>
              Security Without Compromise
            </div>
            <h2 style={{ margin: "6px 0 0", fontSize: 30, letterSpacing: "-0.025em" }}>
              Bank-grade protection on every rupee
            </h2>
          </div>

          <div className="card" style={{ padding: 32 }}>
            <div className="grid-3" style={{ alignItems: "start" }}>
              <div>
                <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 8 }}>
                  <CheckCircle2 size={18} color="#047857" />
                  <h3 style={{ margin: 0, fontSize: 16 }}>1. Explainable Balances</h3>
                </div>
                <p style={{ margin: 0, fontSize: 13.5, color: "var(--text-secondary)", lineHeight: 1.65 }}>
                  Every unit in your wallet traces back to a permanent, verified receipt—complete clarity with zero surprise deductions.
                </p>
              </div>
              <div>
                <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 8 }}>
                  <Lock size={18} color="#6d28d9" />
                  <h3 style={{ margin: 0, fontSize: 16 }}>2. Protected on Every Tap</h3>
                </div>
                <p style={{ margin: 0, fontSize: 13.5, color: "var(--text-secondary)", lineHeight: 1.65 }}>
                  Authenticator 2FA, custom daily limits, high-value step-up checks, active session control, and 1-tap freeze.
                </p>
              </div>
              <div>
                <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 8 }}>
                  <ShieldCheck size={18} color="#b45309" />
                  <h3 style={{ margin: 0, fontSize: 16 }}>3. Double-Tap & Network Safe</h3>
                </div>
                <p style={{ margin: 0, fontSize: 13.5, color: "var(--text-secondary)", lineHeight: 1.65 }}>
                  Spotty signal or accidental double-clicks never debit you twice, while pending payouts stay cleanly protected.
                </p>
              </div>
            </div>
          </div>
        </section>

        {/* Bold Final CTA Banner */}
        <section
          className="card card-hero"
          style={{
            padding: "44px 42px",
            marginBottom: 42,
            display: "flex",
            justifyContent: "space-between",
            alignItems: "center",
            flexWrap: "wrap",
            gap: 24,
          }}
        >
          <div style={{ maxWidth: 620 }}>
            <div style={{ fontSize: 12, fontWeight: 700, color: "#e8d09e", letterSpacing: "0.09em", marginBottom: 8 }}>
              NEXAPAY · ONE TAP. INFINITE POSSIBILITIES.
            </div>
            <h2 style={{ margin: "0 0 8px", fontSize: 30, color: "#ffffff", letterSpacing: "-0.028em" }}>
              Your money, effortlessly elevated.
            </h2>
            <p style={{ margin: 0, fontSize: 15, color: "#cbd5e1" }}>
              Claim your free NexaPay wallet today and experience calmer, faster digital payments.
            </p>
          </div>
          <div style={{ display: "flex", gap: 12, flexWrap: "wrap" }}>
            <Link to={user ? "/dashboard" : "/auth/register"} className="btn btn-primary" style={{ padding: "13px 26px", fontSize: 15, borderRadius: 12 }}>
              {user ? "Open Dashboard" : "Get Started Free"} <ArrowRight size={16} />
            </Link>
            {!user && (
              <Link to="/auth/login" className="btn btn-secondary" style={{ padding: "13px 22px", fontSize: 15, borderRadius: 12 }}>
                Sign In
              </Link>
            )}
          </div>
        </section>

        {/* Editorial Footer */}
        <footer
          style={{
            borderTop: "1px solid var(--border-subtle)",
            paddingTop: 24,
            display: "flex",
            justifyContent: "space-between",
            alignItems: "center",
            flexWrap: "wrap",
            gap: 14,
            fontSize: 13,
            color: "var(--text-muted)",
          }}
        >
          <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
            <NexoraLogo size={26} subtitle="" />
            <span>© 2026 NexaPay · One Tap. Infinite Possibilities.</span>
          </div>
          <div style={{ display: "flex", gap: 22, fontWeight: 600 }}>
            <Link to="/auth/register">Open Account</Link>
            <Link to="/auth/login">Sign In</Link>
            <Link to="/auth/reset-password">Recover Access</Link>
          </div>
        </footer>
      </div>
    </div>
  );
};
