import React, { useEffect, useState } from "react";
import { Link, NavLink, useLocation, useNavigate } from "react-router-dom";
import {
  Activity,
  ArrowDownLeft,
  ArrowLeftRight,
  ArrowUpRight,
  Bell,
  Building2,
  CalendarClock,
  CreditCard,
  Globe,
  LayoutDashboard,
  LifeBuoy,
  LogOut,
  Menu,
  QrCode,
  RotateCcw,
  ScanLine,
  Search,
  ShieldAlert,
  ShieldCheck,
  User,
  Wallet as WalletIcon,
  WifiOff,
  X,
} from "lucide-react";
import { CommandPalette } from "./CommandPalette";
import { NexoraLogo } from "./NexoraLogo";
import { ReceiveQrModal } from "./ReceiveQrModal";
import { ScanQrModal } from "./ScanQrModal";
import { ToastStack } from "./ToastStack";
import { apiRequest } from "../services/api";
import { useAuth } from "../context/AuthContext";

const ADMIN_ROLES = new Set([
  "SUPPORT_AGENT",
  "RISK_OFFICER",
  "FINANCE_OPERATOR",
  "APPROVER",
  "ADMIN",
  "SUPER_ADMIN",
]);

export const AppLayout: React.FC<{ title: string; subtitle?: string; children: React.ReactNode }> = ({
  title,
  subtitle,
  children,
}) => {
  const { user, wallets, notifications, unreadCount, wsConnected, refreshAll, logout } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [searchOpen, setSearchOpen] = useState(false);
  const [scanOpen, setScanOpen] = useState(false);
  const [receiveQrOpen, setReceiveQrOpen] = useState(false);
  const [bellOpen, setBellOpen] = useState(false);
  const [isOnline, setIsOnline] = useState(() => (typeof navigator !== "undefined" ? navigator.onLine : true));
  const primaryWallet = wallets.find((w) => w.is_default) || wallets[0];

  useEffect(() => {
    const onOnline = () => setIsOnline(true);
    const onOffline = () => setIsOnline(false);
    window.addEventListener("online", onOnline);
    window.addEventListener("offline", onOffline);
    return () => {
      window.removeEventListener("online", onOnline);
      window.removeEventListener("offline", onOffline);
    };
  }, []);

  useEffect(() => {
    setDrawerOpen(false);
    setBellOpen(false);
  }, [location.pathname]);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setSearchOpen((prev) => !prev);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  const handleLogout = async () => {
    await logout();
    navigate("/");
  };

  const initials = (user?.full_name || "NP")
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((part) => part[0]?.toUpperCase() || "")
    .join("");

  return (
    <div className="app-shell">
      <div className={`drawer-backdrop ${drawerOpen ? "open" : ""}`} onClick={() => setDrawerOpen(false)} />
      <aside className={`sidebar ${drawerOpen ? "open" : ""}`}>
        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between" }}>
          <NavLink to="/dashboard" className="brand-mark">
            <NexoraLogo size={36} darkSurface subtitle="A smarter payment experience." />
          </NavLink>
          {drawerOpen && (
            <button
              type="button"
              onClick={() => setDrawerOpen(false)}
              className="mobile-menu-btn"
              style={{ background: "rgba(255,255,255,0.1)", color: "#fff", borderColor: "rgba(255,255,255,0.18)" }}
              aria-label="Close navigation menu"
            >
              <X size={17} />
            </button>
          )}
        </div>

        <div>
          <div className="nav-section-label">Wallet & Payments</div>
          <nav style={{ display: "flex", flexDirection: "column", gap: 3 }}>
            <NavLink to="/dashboard" className={({ isActive }) => `nav-link ${isActive ? "active" : ""}`}>
              <span style={{ display: "flex", alignItems: "center", gap: 9 }}>
                <LayoutDashboard size={16} /> Overview
              </span>
            </NavLink>
            <NavLink to="/wallets" className={({ isActive }) => `nav-link ${isActive ? "active" : ""}`}>
              <span style={{ display: "flex", alignItems: "center", gap: 9 }}>
                <WalletIcon size={16} /> Wallets & Limits
              </span>
            </NavLink>
            <NavLink to="/exchange" className={({ isActive }) => `nav-link ${isActive ? "active" : ""}`}>
              <span style={{ display: "flex", alignItems: "center", gap: 9 }}>
                <Globe size={16} /> Currency Exchange
              </span>
            </NavLink>
            <NavLink to="/add-money" className={({ isActive }) => `nav-link ${isActive ? "active" : ""}`}>
              <span style={{ display: "flex", alignItems: "center", gap: 9 }}>
                <ArrowDownLeft size={16} /> Add Money
              </span>
            </NavLink>
            <NavLink to="/send" className={({ isActive }) => `nav-link ${isActive ? "active" : ""}`}>
              <span style={{ display: "flex", alignItems: "center", gap: 9 }}>
                <ArrowUpRight size={16} /> Send Money
              </span>
            </NavLink>
            <NavLink to="/requests" className={({ isActive }) => `nav-link ${isActive ? "active" : ""}`}>
              <span style={{ display: "flex", alignItems: "center", gap: 9 }}>
                <ArrowLeftRight size={16} /> Request Money
              </span>
            </NavLink>
            <NavLink to="/withdraw" className={({ isActive }) => `nav-link ${isActive ? "active" : ""}`}>
              <span style={{ display: "flex", alignItems: "center", gap: 9 }}>
                <CreditCard size={16} /> Withdraw
              </span>
            </NavLink>
            <NavLink to="/merchants" className={({ isActive }) => `nav-link ${isActive ? "active" : ""}`}>
              <span style={{ display: "flex", alignItems: "center", gap: 9 }}>
                <Building2 size={16} /> Merchants & QR
              </span>
            </NavLink>
          </nav>
        </div>

        <div>
          <div className="nav-section-label">Statements & Billing</div>
          <nav style={{ display: "flex", flexDirection: "column", gap: 3 }}>
            <NavLink to="/transactions" className={({ isActive }) => `nav-link ${isActive ? "active" : ""}`}>
              <span style={{ display: "flex", alignItems: "center", gap: 9 }}>
                <Activity size={16} /> Activity & Statements
              </span>
            </NavLink>
            <NavLink to="/refunds" className={({ isActive }) => `nav-link ${isActive ? "active" : ""}`}>
              <span style={{ display: "flex", alignItems: "center", gap: 9 }}>
                <RotateCcw size={16} /> Refunds
              </span>
            </NavLink>
            <NavLink to="/recurring" className={({ isActive }) => `nav-link ${isActive ? "active" : ""}`}>
              <span style={{ display: "flex", alignItems: "center", gap: 9 }}>
                <CalendarClock size={16} /> Recurring Payments
              </span>
            </NavLink>
            <NavLink to="/disputes" className={({ isActive }) => `nav-link ${isActive ? "active" : ""}`}>
              <span style={{ display: "flex", alignItems: "center", gap: 9 }}>
                <ShieldAlert size={16} /> Transaction Disputes
              </span>
            </NavLink>
            <NavLink to="/support" className={({ isActive }) => `nav-link ${isActive ? "active" : ""}`}>
              <span style={{ display: "flex", alignItems: "center", gap: 9 }}>
                <LifeBuoy size={16} /> Help & Support Desk
              </span>
            </NavLink>
          </nav>
        </div>

        <div>
          <div className="nav-section-label">Account & Security</div>
          <nav style={{ display: "flex", flexDirection: "column", gap: 3 }}>
            <NavLink to="/notifications" className={({ isActive }) => `nav-link ${isActive ? "active" : ""}`}>
              <span style={{ display: "flex", alignItems: "center", gap: 9 }}>
                <Bell size={16} /> Notifications
              </span>
              {unreadCount > 0 && (
                <span className="badge badge-success" style={{ padding: "1px 7px", fontSize: 10.5 }}>
                  {unreadCount}
                </span>
              )}
            </NavLink>
            <NavLink to="/security" className={({ isActive }) => `nav-link ${isActive ? "active" : ""}`}>
              <span style={{ display: "flex", alignItems: "center", gap: 9 }}>
                <ShieldCheck size={16} /> Security & Devices
              </span>
            </NavLink>
            <NavLink to="/profile" className={({ isActive }) => `nav-link ${isActive ? "active" : ""}`}>
              <span style={{ display: "flex", alignItems: "center", gap: 9 }}>
                <User size={16} /> Profile & Verification
              </span>
            </NavLink>
            {user && ADMIN_ROLES.has(user.role) && (
              <NavLink to="/admin" className={({ isActive }) => `nav-link ${isActive ? "active" : ""}`}>
                <span style={{ display: "flex", alignItems: "center", gap: 9, color: "#c4b5fd" }}>
                  <ShieldAlert size={16} /> Admin Operations
                </span>
              </NavLink>
            )}
          </nav>
        </div>

        <div
          style={{
            marginTop: "auto",
            padding: "14px 10px 4px",
            borderTop: "1px solid rgba(255,255,255,0.09)",
          }}
        >
          <div style={{ display: "flex", alignItems: "center", gap: 10, marginBottom: 12 }}>
            <div
              style={{
                width: 34,
                height: 34,
                borderRadius: "50%",
                background: "linear-gradient(135deg, #5b21b6 0%, #c9a25e 100%)",
                color: "#ffffff",
                display: "grid",
                placeItems: "center",
                fontWeight: 700,
                fontSize: 12.5,
                flexShrink: 0,
              }}
            >
              {initials}
            </div>
            <div style={{ minWidth: 0 }}>
              <div
                style={{
                  fontSize: 12.5,
                  fontWeight: 600,
                  color: "#f8fafc",
                  whiteSpace: "nowrap",
                  overflow: "hidden",
                  textOverflow: "ellipsis",
                }}
              >
                {user?.full_name}
              </div>
              <div
                style={{
                  fontSize: 11,
                  color: "#94a3b8",
                  whiteSpace: "nowrap",
                  overflow: "hidden",
                  textOverflow: "ellipsis",
                }}
              >
                {user?.pay_handle ? `@${user.pay_handle} · ` : ""}
                {user?.email}
              </div>
            </div>
          </div>
          <button className="btn btn-secondary" style={{ width: "100%" }} onClick={handleLogout}>
            <LogOut size={15} /> Sign Out
          </button>
        </div>
      </aside>

      <div className="main-area">
        <header className="topbar">
          <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
            <button
              type="button"
              className="mobile-menu-btn"
              onClick={() => setDrawerOpen(true)}
              aria-label="Open navigation menu"
            >
              <Menu size={18} />
            </button>
            <div>
              <h1 style={{ margin: 0, fontSize: 18, fontWeight: 700, letterSpacing: "-0.02em" }}>{title}</h1>
              {subtitle && <div style={{ fontSize: 12, color: "var(--text-secondary)" }}>{subtitle}</div>}
            </div>
          </div>
          <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
            <button
              type="button"
              className="btn btn-secondary"
              style={{ padding: "6px 10px", fontSize: 12.5, gap: 6 }}
              onClick={() => setScanOpen(true)}
              title="Scan QR Code or @handle"
            >
              <ScanLine size={14} /> Scan &amp; Pay
            </button>
            <button
              type="button"
              className="btn btn-secondary"
              style={{ padding: "6px 10px", fontSize: 12.5, gap: 6 }}
              onClick={() => setReceiveQrOpen(true)}
              title="Show my Receive QR"
            >
              <QrCode size={14} /> My QR
            </button>
            <button
              type="button"
              className="btn btn-secondary"
              style={{ padding: "6px 11px", fontSize: 12.5, gap: 7 }}
              onClick={() => setSearchOpen(true)}
              title="Quick Search (Ctrl+K)"
            >
              <Search size={14} /> Search <kbd style={{ fontSize: 10, padding: "1px 5px", background: "#f1f5f9", borderRadius: 4 }}>Ctrl+K</kbd>
            </button>
            <div className="badge badge-neutral" title="Real-time account update stream">
              <span
                style={{
                  width: 7,
                  height: 7,
                  borderRadius: "50%",
                  background: wsConnected ? "#059669" : "#d97706",
                }}
              />
              {wsConnected ? "Live" : "Syncing"}
            </div>
            <div style={{ position: "relative" }}>
              <button
                type="button"
                className="btn btn-secondary"
                style={{ padding: "6px 10px", fontSize: 12.5 }}
                title="Notifications"
                onClick={() => setBellOpen((o) => !o)}
              >
                <Bell size={14} />
                {unreadCount > 0 && (
                  <span className="badge badge-info" style={{ padding: "1px 6px", fontSize: 10.5 }}>
                    {unreadCount}
                  </span>
                )}
              </button>
              {bellOpen && (
                <div className="nx-popover">
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 8 }}>
                    <strong style={{ fontSize: 13 }}>Notifications</strong>
                    <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
                      {unreadCount > 0 && (
                        <button
                          type="button"
                          onClick={async () => {
                            await apiRequest("/notifications/read-all", { method: "POST" });
                            await refreshAll();
                          }}
                          style={{ border: "none", background: "transparent", color: "var(--text-accent)", fontSize: 11.5, fontWeight: 600, cursor: "pointer" }}
                        >
                          Mark all read
                        </button>
                      )}
                      <Link to="/notifications" style={{ fontSize: 11.5, color: "var(--text-secondary)", fontWeight: 600 }}>
                        View all
                      </Link>
                    </div>
                  </div>
                  <div style={{ display: "flex", flexDirection: "column", gap: 6, maxHeight: 280, overflowY: "auto" }}>
                    {notifications.length === 0 ? (
                      <div style={{ fontSize: 12, color: "var(--text-muted)", padding: 12, textAlign: "center" }}>
                        No alerts yet.
                      </div>
                    ) : (
                      notifications.slice(0, 5).map((n) => (
                        <div key={n.id} className="surface-inset" style={{ padding: "8px 10px", opacity: n.is_read ? 0.72 : 1 }}>
                          <div style={{ fontSize: 12.5, fontWeight: 700 }}>{n.title}</div>
                          <div style={{ fontSize: 11.5, color: "var(--text-secondary)", marginTop: 2 }}>{n.message}</div>
                        </div>
                      ))
                    )}
                  </div>
                </div>
              )}
            </div>
            {primaryWallet && (
              <Link
                to="/wallets"
                className="tabular"
                style={{
                  padding: "6px 13px",
                  borderRadius: 10,
                  background: "#f5f3ff",
                  border: "1px solid #ddd6fe",
                  fontSize: 13,
                  fontWeight: 700,
                  color: "#5b21b6",
                }}
                title="Primary Wallet Available Balance"
              >
                {primaryWallet.available_formatted}
              </Link>
            )}
          </div>
        </header>
        {!isOnline && (
          <div
            className="alert alert-warning"
            style={{
              margin: "12px 30px 0",
              display: "flex",
              alignItems: "center",
              justifyContent: "space-between",
              gap: 10,
            }}
          >
            <span style={{ display: "inline-flex", alignItems: "center", gap: 8, fontWeight: 600 }}>
              <WifiOff size={16} /> Offline Mode: Viewing last synced data. Reconnect before submitting payments.
            </span>
            <button type="button" className="btn btn-secondary" style={{ padding: "4px 10px", fontSize: 12 }} onClick={() => void refreshAll()}>
              Retry Sync
            </button>
          </div>
        )}
        <div
          style={{
            margin: "12px 30px 0",
            padding: "7px 14px",
            borderRadius: 10,
            background: "rgba(109, 40, 217, 0.08)",
            border: "1px solid rgba(109, 40, 217, 0.2)",
            fontSize: 12,
            color: "var(--text-secondary)",
            display: "flex",
            justifyContent: "space-between",
            alignItems: "center",
            gap: 8,
            flexWrap: "wrap",
          }}
        >
          <span>
            <strong style={{ color: "var(--text-accent)" }}>SIMULATED RAIL MODE:</strong>{" "}
            Balances, bank funding/payouts, KYC tiers, and FX rates run on the NexaPay simulator using virtual demo funds (no real money transfers).
          </span>
        </div>
        <main className="page-content">{children}</main>
      </div>
      <ToastStack />
      <CommandPalette open={searchOpen} onClose={() => setSearchOpen(false)} />
      <ScanQrModal open={scanOpen} onClose={() => setScanOpen(false)} />
      <ReceiveQrModal open={receiveQrOpen} onClose={() => setReceiveQrOpen(false)} />
    </div>
  );
};
