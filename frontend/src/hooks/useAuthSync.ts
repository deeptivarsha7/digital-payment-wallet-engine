import { useEffect, useRef } from "react";

export const AUTH_SYNC_CHANNEL_NAME = "nexora-auth-sync";

export type AuthSyncEvent =
  | { type: "LOGOUT"; senderId: string; ts: number }
  | { type: "SESSION_UPDATED"; senderId: string; ts: number }
  | { type: "WALLET_REFRESH"; senderId: string; ts: number };

const TAB_SENDER_ID =
  typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
    ? crypto.randomUUID()
    : `tab-${Date.now()}-${Math.random().toString(16).slice(2)}`;

export function broadcastAuthEvent(type: AuthSyncEvent["type"]): void {
  if (typeof BroadcastChannel === "undefined") return;
  try {
    const channel = new BroadcastChannel(AUTH_SYNC_CHANNEL_NAME);
    const payload: AuthSyncEvent = {
      type,
      senderId: TAB_SENDER_ID,
      ts: Date.now(),
    };
    channel.postMessage(payload);
    channel.close();
  } catch {
    // Graceful no-op when BroadcastChannel is restricted or unavailable
  }
}

export function useAuthSync(handlers: {
  onRemoteLogout: () => void;
  onRemoteSessionUpdated: () => void;
}): void {
  const handlersRef = useRef(handlers);
  handlersRef.current = handlers;

  useEffect(() => {
    if (typeof BroadcastChannel === "undefined") return;
    let channel: BroadcastChannel | null = null;
    try {
      channel = new BroadcastChannel(AUTH_SYNC_CHANNEL_NAME);
      channel.onmessage = (ev: MessageEvent<AuthSyncEvent>) => {
        const msg = ev.data;
        if (!msg || msg.senderId === TAB_SENDER_ID) return;
        if (msg.type === "LOGOUT") {
          handlersRef.current.onRemoteLogout();
        } else if (msg.type === "SESSION_UPDATED" || msg.type === "WALLET_REFRESH") {
          handlersRef.current.onRemoteSessionUpdated();
        }
      };
    } catch {
      return;
    }
    return () => {
      try {
        channel?.close();
      } catch {
        // ignore close failure
      }
    };
  }, []);
}
