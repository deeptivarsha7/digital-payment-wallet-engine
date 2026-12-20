import React from "react";
import { Link, NavLink, useNavigate } from "react-router-dom";
import {
  Activity,
  ArrowDownLeft,
  ArrowLeftRight,
  ArrowUpRight,
  Bell,
  Building2,
  CalendarClock,
  CreditCard,
  LayoutDashboard,
  LogOut,
  RotateCcw,
  ShieldAlert,
  ShieldCheck,
  User,
  Wallet as WalletIcon,
} from "lucide-react";
import { NexoraLogo } from "./NexoraLogo";
import { useAuth } from "../context/AuthContext";

const ADMIN_ROLES = new Set(["SUPPORT_AGENT", "FINANCE_OPERATOR", "ADMIN", "SUPER_ADMIN"]);

export const AppLayout: React.FC<{ title: string; subtitle?: string; children: React.ReactNode }> = ({
  title,
  subtitle,
  children,
}) => {
  const { user, wallets, unreadCount, wsConnected, logout } = useAuth();
  const navigate = useNavigate();
  const primaryWallet = wallets.find((w) => w.is_default) || wallets[0];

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
      <aside className="sidebar">
        <NavLink to="/dashboard" className="brand-mark">
          <NexoraLogo size={36} darkSurface subtitle="A smarter payment experience." />
        </NavLink>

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
                <ShieldAlert size={16} /> Help & Disputes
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
                <span style={{ display: "flex", alignItems: "center", gap: 9, color: "#93c5fd" }}>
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
                background: "linear-gradient(135deg, #2563eb 0%, #6366f1 100%)",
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
          <div>
            <h1 style={{ margin: 0, fontSize: 18, fontWeight: 700, letterSpacing: "-0.02em" }}>{title}</h1>
            {subtitle && <div style={{ fontSize: 12, color: "var(--text-secondary)" }}>{subtitle}</div>}
          </div>
          <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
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
            <Link
              to="/notifications"
              className="btn btn-secondary"
              style={{ padding: "6px 10px", fontSize: 12.5 }}
              title="Notifications"
            >
              <Bell size={14} />
              {unreadCount > 0 && (
                <span className="badge badge-info" style={{ padding: "1px 6px", fontSize: 10.5 }}>
                  {unreadCount}
                </span>
              )}
            </Link>
            {primaryWallet && (
              <Link
                to="/wallets"
                className="tabular"
                style={{
                  padding: "6px 13px",
                  borderRadius: 10,
                  background: "#eef2ff",
                  border: "1px solid #c7d2fe",
                  fontSize: 13,
                  fontWeight: 700,
                  color: "#1e40af",
                }}
                title="Primary Wallet Available Balance"
              >
                {primaryWallet.available_formatted}
              </Link>
            )}
          </div>
        </header>
        <main className="page-content">{children}</main>
      </div>
    </div>
  );
};
