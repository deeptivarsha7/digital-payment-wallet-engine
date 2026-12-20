import React, { createContext, useCallback, useContext, useEffect, useState } from "react";
import { apiRequest, clearStoredTokens, getStoredTokens, setStoredTokens } from "../services/api";
import type { NotificationItem, UserProfile, Wallet } from "../types";

interface AuthContextValue {
  user: UserProfile | null;
  wallets: Wallet[];
  notifications: NotificationItem[];
  unreadCount: number;
  wsConnected: boolean;
  loading: boolean;
  refreshAll: () => Promise<void>;
  loginWithTokens: (access: string, refresh: string, user: UserProfile) => Promise<void>;
  logout: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export const AuthProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const [user, setUser] = useState<UserProfile | null>(null);
  const [wallets, setWallets] = useState<Wallet[]>([]);
  const [notifications, setNotifications] = useState<NotificationItem[]>([]);
  const [unreadCount, setUnreadCount] = useState(0);
  const [wsConnected, setWsConnected] = useState(false);
  const [loading, setLoading] = useState(true);

  const refreshAll = useCallback(async () => {
    const { accessToken } = getStoredTokens();
    if (!accessToken) {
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
    } catch {
      clearStoredTokens();
      setUser(null);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    refreshAll();
  }, [refreshAll]);

  useEffect(() => {
    if (!user) {
      setWsConnected(false);
      return;
    }
    const { accessToken } = getStoredTokens();
    if (!accessToken) return;
    const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
    const wsUrl = `${proto}//${window.location.host}/ws/notifications?token=${encodeURIComponent(accessToken)}`;
    let ws: WebSocket | null = null;
    try {
      ws = new WebSocket(wsUrl);
      ws.onopen = () => setWsConnected(true);
      ws.onclose = () => setWsConnected(false);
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
            refreshAll();
          }
        } catch {
          // ignore heartbeat text
        }
      };
    } catch {
      setWsConnected(false);
    }
    return () => {
      if (ws) ws.close();
    };
  }, [user, refreshAll]);

  const loginWithTokens = async (access: string, refresh: string, profile: UserProfile) => {
    setStoredTokens(access, refresh);
    setUser(profile);
    await refreshAll();
  };

  const logout = async () => {
    try {
      await apiRequest("/auth/logout", { method: "POST" });
    } catch {
      // ignore if token already expired
    }
    clearStoredTokens();
    setUser(null);
    setWallets([]);
    setNotifications([]);
    setUnreadCount(0);
  };

  return (
    <AuthContext.Provider
      value={{
        user,
        wallets,
        notifications,
        unreadCount,
        wsConnected,
        loading,
        refreshAll,
        loginWithTokens,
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
