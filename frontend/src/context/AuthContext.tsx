import React, { createContext, useCallback, useContext, useEffect, useRef, useState } from "react";
import { broadcastAuthEvent, useAuthSync } from "../hooks/useAuthSync";
import { ApiError, apiRequest, attemptTokenRefresh, clearSessionState, getAccessToken, setAccessToken } from "../services/api";
import type { NotificationItem, UserProfile, Wallet } from "../types";

export interface ToastMessage {
  id: string;
  title: string;
  message: string;
  severity: "INFO" | "SUCCESS" | "WARNING" | "ALERT";
}

interface AuthContextValue {
  user: UserProfile | null;
  wallets: Wallet[];
  notifications: NotificationItem[];
  unreadCount: number;
  wsConnected: boolean;
  realtimeVersion: number;
  toasts: ToastMessage[];
  loading: boolean;
  refreshAll: () => Promise<void>;
  pushToast: (toast: Omit<ToastMessage, "id">) => void;
  dismissToast: (id: string) => void;
  loginWithSession: (access: string, user: UserProfile) => Promise<void>;
  logout: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export const AuthProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const [user, setUser] = useState<UserProfile | null>(null);
  const [wallets, setWallets] = useState<Wallet[]>([]);
  const [notifications, setNotifications] = useState<NotificationItem[]>([]);
  const [unreadCount, setUnreadCount] = useState(0);
  const [wsConnected, setWsConnected] = useState(false);
  const [realtimeVersion, setRealtimeVersion] = useState(0);
  const [toasts, setToasts] = useState<ToastMessage[]>([]);
  const [loading, setLoading] = useState(true);
  const refreshInFlightRef = useRef<Promise<void> | null>(null);

  const dismissToast = useCallback((id: string) => {
    setToasts((prev) => prev.filter((t) => t.id !== id));
  }, []);

  const pushToast = useCallback((toast: Omit<ToastMessage, "id">) => {
    const id = `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
    setToasts((prev) => [{ ...toast, id }, ...prev].slice(0, 4));
    window.setTimeout(() => {
      setToasts((prev) => prev.filter((t) => t.id !== id));
    }, 5200);
  }, []);

  const refreshAll = useCallback(async () => {
    if (refreshInFlightRef.current) {
      return refreshInFlightRef.current;
    }
    const run = (async () => {
      let token = getAccessToken();
      if (!token) {
        token = await attemptTokenRefresh();
      }
      if (!token) {
        setUser(null);
        setWallets([]);
        setNotifications([]);
        setUnreadCount(0);
        setLoading(false);
        return;
      }
      try {
        const [me, wResp, nResp] = await Promise.all([
          apiRequest<UserProfile>("/users/me"),
          apiRequest<{ items: Wallet[] }>("/wallets"),
          apiRequest<{ unread_count: number; items: NotificationItem[] }>("/notifications?limit=30"),
        ]);
        setUser(me);
        setWallets(wResp.items);
        setNotifications(nResp.items);
        setUnreadCount(nResp.unread_count);
      } catch (err) {
        if (err instanceof ApiError && err.status === 401) {
          clearSessionState();
          setUser(null);
          setWallets([]);
          setNotifications([]);
          setUnreadCount(0);
        }
      } finally {
        setLoading(false);
      }
    })();
    refreshInFlightRef.current = run;
    try {
      await run;
    } finally {
      if (refreshInFlightRef.current === run) {
        refreshInFlightRef.current = null;
      }
    }
  }, []);

  useEffect(() => {
    refreshAll();
  }, [refreshAll]);

  useAuthSync({
    onRemoteLogout: () => {
      clearSessionState();
      setUser(null);
      setWallets([]);
      setNotifications([]);
      setUnreadCount(0);
    },
    onRemoteSessionUpdated: () => {
      void refreshAll();
    },
  });

  const activeUserId = user?.id || null;

  useEffect(() => {
    if (!activeUserId) {
      setWsConnected(false);
      return;
    }
    let cancelled = false;
    let ws: WebSocket | null = null;
    let reconnectTimer: number | null = null;
    let attempt = 0;

    const connectWebSocket = async () => {
      if (cancelled) return;
      try {
        const { ticket } = await apiRequest<{ ticket: string }>("/auth/ws-ticket", { method: "POST" });
        if (cancelled) return;
        const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
        const wsUrl = `${proto}//${window.location.host}/ws/notifications`;
        ws = new WebSocket(wsUrl, ["nexora.v1", `nexora.ticket.${ticket}`]);
        ws.onopen = () => {
          attempt = 0;
          setWsConnected(true);
        };
        ws.onclose = () => {
          setWsConnected(false);
          if (!cancelled) {
            attempt += 1;
            const delayMs = Math.min(15000, 1000 * Math.pow(2, Math.min(attempt - 1, 4)));
            reconnectTimer = window.setTimeout(() => {
              void connectWebSocket();
            }, delayMs);
          }
        };
        ws.onmessage = (ev) => {
          try {
            const data = JSON.parse(ev.data);
            if (data.type === "NOTIFICATION") {
              setNotifications((prev) => [
                {
                  id: data.id,
                  title: data.title,
                  message: data.message,
                  category: data.category,
                  severity: data.severity,
                  is_read: false,
                  created_at: data.created_at,
                },
                ...prev,
              ]);
              setUnreadCount((c) => c + 1);
              setRealtimeVersion((v) => v + 1);
              pushToast({
                title: data.title || "Live Account Update",
                message: data.message || "Wallet state updated.",
                severity: data.severity || "INFO",
              });
              refreshAll();
            }
          } catch {
            // ignore heartbeat text
          }
        };
      } catch {
        setWsConnected(false);
        if (!cancelled) {
          attempt += 1;
          const delayMs = Math.min(15000, 1000 * Math.pow(2, Math.min(attempt - 1, 4)));
          reconnectTimer = window.setTimeout(() => {
            void connectWebSocket();
          }, delayMs);
        }
      }
    };

    void connectWebSocket();
    return () => {
      cancelled = true;
      if (reconnectTimer !== null) window.clearTimeout(reconnectTimer);
      if (ws) ws.close();
    };
  }, [activeUserId, refreshAll, pushToast]);

  const loginWithSession = async (access: string, profile: UserProfile) => {
    setAccessToken(access);
    setUser(profile);
    setLoading(false);
    broadcastAuthEvent("SESSION_UPDATED");
    await refreshAll();
  };

  const logout = async () => {
    try {
      await apiRequest("/auth/logout", { method: "POST" });
    } catch {
      // ignore if token already expired
    }
    clearSessionState();
    setUser(null);
    setWallets([]);
    setNotifications([]);
    setUnreadCount(0);
    broadcastAuthEvent("LOGOUT");
  };

  return (
    <AuthContext.Provider
      value={{
        user,
        wallets,
        notifications,
        unreadCount,
        wsConnected,
        realtimeVersion,
        toasts,
        loading,
        refreshAll,
        pushToast,
        dismissToast,
        loginWithSession,
        logout,
      }}
    >
      {children}
    </AuthContext.Provider>
  );
};

export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside AuthProvider");
  return ctx;
}
