import React from "react";
import { AlertTriangle, CheckCircle2, Info, X } from "lucide-react";
import { useAuth } from "../context/AuthContext";

export const ToastStack: React.FC = () => {
  const { toasts, dismissToast } = useAuth();
  if (toasts.length === 0) return null;

  return (
    <div
      aria-live="polite"
      style={{
        position: "fixed",
        right: 22,
        bottom: 22,
        zIndex: 80,
        display: "flex",
        flexDirection: "column",
        gap: 10,
        maxWidth: 360,
        width: "calc(100vw - 32px)",
      }}
    >
      {toasts.map((t) => {
        const isErr = t.severity === "ALERT" || t.severity === "WARNING";
        const isOk = t.severity === "SUCCESS";
        return (
          <div
            key={t.id}
            className="animate-in"
            style={{
              background: "#0e0b18",
              color: "#f8fafc",
              border: `1px solid ${isErr ? "rgba(232, 208, 158, 0.45)" : isOk ? "rgba(52, 211, 153, 0.45)" : "rgba(167, 139, 250, 0.42)"}`,
              borderRadius: 14,
              padding: "13px 14px",
              boxShadow: "0 20px 44px rgba(10, 7, 20, 0.44)",
              display: "flex",
              alignItems: "flex-start",
              gap: 11,
            }}
          >
            <div style={{ marginTop: 2, flexShrink: 0 }}>
              {isErr ? (
                <AlertTriangle size={17} color="#e8d09e" />
              ) : isOk ? (
                <CheckCircle2 size={17} color="#34d399" />
              ) : (
                <Info size={17} color="#a78bfa" />
              )}
            </div>
            <div style={{ flex: 1, minWidth: 0 }}>
              <div style={{ fontSize: 13, fontWeight: 700 }}>{t.title}</div>
              <div style={{ fontSize: 12, color: "#cbd5e1", marginTop: 2, lineHeight: 1.45 }}>
                {t.message}
              </div>
            </div>
            <button
              type="button"
              onClick={() => dismissToast(t.id)}
              aria-label="Dismiss alert"
              style={{
                background: "transparent",
                border: "none",
                color: "#94a3b8",
                cursor: "pointer",
                padding: 2,
              }}
            >
              <X size={15} />
            </button>
          </div>
        );
      })}
    </div>
  );
};
