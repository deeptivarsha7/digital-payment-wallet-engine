import React, { useEffect, useState } from "react";
import { Sliders } from "lucide-react";
import { AppLayout } from "../../components/Layout";
import { StatusBadge } from "../../components/StatusBadge";
import { useAuth } from "../../context/AuthContext";
import { apiRequest, ApiError } from "../../services/api";
import type { NotificationPreferenceItem } from "../../types";

export const NotificationsFeaturePage: React.FC = () => {
  const { notifications, refreshAll } = useAuth();
  const [prefs, setPrefs] = useState<NotificationPreferenceItem | null>(null);
  const [saving, setSaving] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    apiRequest<NotificationPreferenceItem>("/notifications/preferences")
      .then(setPrefs)
      .catch(() => {});
  }, []);

  const markRead = async (id: string) => {
    await apiRequest(`/notifications/${id}/read`, { method: "POST" });
    await refreshAll();
  };

  const markAll = async () => {
    await apiRequest("/notifications/read-all", { method: "POST" });
    await refreshAll();
  };

  const savePrefs = async (next: NotificationPreferenceItem) => {
    setPrefs(next);
    setSaving(true);
    setErr(null);
    setMsg(null);
    try {
      const updated = await apiRequest<NotificationPreferenceItem>("/notifications/preferences", {
        method: "PUT",
        body: {
          in_app_enabled: next.in_app_enabled,
          email_enabled: next.email_enabled,
          sms_enabled: next.sms_enabled,
          security_alerts_only: next.security_alerts_only,
        },
      });
      setPrefs(updated);
      setMsg("Notification preferences saved.");
    } catch (e2) {
      setErr(e2 instanceof ApiError ? e2.message : "Failed to save notification preferences.");
    } finally {
      setSaving(false);
    }
  };

  return (
    <AppLayout title="Notifications & Alert Channels" subtitle="Real-time WebSocket inbox and persistent channel delivery preferences">
      {msg && <div className="alert alert-success">{msg}</div>}
      {err && <div className="alert alert-error">{err}</div>}

      <div className="grid-2" style={{ alignItems: "start" }}>
        <div className="card">
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 14 }}>
            <h3 style={{ margin: 0 }}>Inbox</h3>
            <button className="btn btn-secondary" onClick={markAll}>Mark All Read</button>
          </div>
          <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
            {notifications.length === 0 ? (
              <div className="surface-inset" style={{ padding: 16, color: "var(--text-muted)", fontSize: 13.5 }}>
                You&apos;re all caught up—no notifications yet.
              </div>
            ) : (
              notifications.map((n) => (
                <div
                  key={n.id}
                  style={{
                    padding: 12,
                    borderRadius: 10,
                    border: "1px solid var(--border-subtle)",
                    background: n.is_read ? "transparent" : "rgba(16,185,129,0.06)",
                    display: "flex",
                    justifyContent: "space-between",
                    alignItems: "center",
                    gap: 10,
                  }}
                >
                  <div>
                    <div style={{ fontWeight: 700, fontSize: 14 }}>
                      {n.title} <StatusBadge status={n.severity} />
                    </div>
                    <div style={{ fontSize: 13, color: "var(--text-secondary)", marginTop: 3 }}>{n.message}</div>
                  </div>
                  {!n.is_read && (
                    <button className="btn btn-secondary" style={{ padding: "4px 10px", fontSize: 12 }} onClick={() => markRead(n.id)}>
                      Mark Read
                    </button>
                  )}
                </div>
              ))
            )}
          </div>
        </div>

        <div className="card">
          <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 12 }}>
            <Sliders size={18} color="#2563eb" />
            <h3 style={{ margin: 0 }}>Channel Preferences</h3>
          </div>
          <p style={{ fontSize: 13, color: "var(--text-secondary)", marginTop: 0 }}>
            Configure how NexaPay delivers transfer receipts, merchant alerts, and step-up security notifications. Email and SMS toggles control simulated external adapters.
          </p>
          {prefs && (
            <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
              <label className="surface-inset" style={{ padding: "10px 12px", display: "flex", justifyContent: "space-between", alignItems: "center", cursor: "pointer" }}>
                <div>
                  <div style={{ fontWeight: 600, fontSize: 13.5 }}>In-App &amp; Live WebSocket Alerts</div>
                  <div style={{ fontSize: 12, color: "var(--text-muted)" }}>Real-time inbox &amp; instant payment toast notifications</div>
                </div>
                <input
                  type="checkbox"
                  checked={prefs.in_app_enabled}
                  disabled={saving}
                  onChange={(e) => void savePrefs({ ...prefs, in_app_enabled: e.target.checked })}
                />
              </label>

              <label className="surface-inset" style={{ padding: "10px 12px", display: "flex", justifyContent: "space-between", alignItems: "center", cursor: "pointer" }}>
                <div>
                  <div style={{ fontWeight: 600, fontSize: 13.5 }}>Email Receipts &amp; Statements</div>
                  <div style={{ fontSize: 12, color: "var(--text-muted)" }}>Simulated email dispatch on settlements &amp; password changes</div>
                </div>
                <input
                  type="checkbox"
                  checked={prefs.email_enabled}
                  disabled={saving}
                  onChange={(e) => void savePrefs({ ...prefs, email_enabled: e.target.checked })}
                />
              </label>

              <label className="surface-inset" style={{ padding: "10px 12px", display: "flex", justifyContent: "space-between", alignItems: "center", cursor: "pointer" }}>
                <div>
                  <div style={{ fontWeight: 600, fontSize: 13.5 }}>SMS Security Alerts</div>
                  <div style={{ fontSize: 12, color: "var(--text-muted)" }}>Simulated SMS alert channel for OTP &amp; high-risk activity</div>
                </div>
                <input
                  type="checkbox"
                  checked={prefs.sms_enabled}
                  disabled={saving}
                  onChange={(e) => void savePrefs({ ...prefs, sms_enabled: e.target.checked })}
                />
              </label>

              <label className="surface-inset" style={{ padding: "10px 12px", display: "flex", justifyContent: "space-between", alignItems: "center", cursor: "pointer" }}>
                <div>
                  <div style={{ fontWeight: 600, fontSize: 13.5 }}>Security Alerts Only</div>
                  <div style={{ fontSize: 12, color: "var(--text-muted)" }}>Mute low-priority promotional or budget threshold alerts</div>
                </div>
                <input
                  type="checkbox"
                  checked={prefs.security_alerts_only}
                  disabled={saving}
                  onChange={(e) => void savePrefs({ ...prefs, security_alerts_only: e.target.checked })}
                />
              </label>
            </div>
          )}
        </div>
      </div>
    </AppLayout>
  );
};
