import { broadcastAuthEvent } from "../hooks/useAuthSync";

const API_BASE = "/api/v1";

export class ApiError extends Error {
  status: number;
  code: string;
  details: Record<string, unknown>;
  requestId?: string;

  constructor(
    status: number,
    code: string,
    message: string,
    details: Record<string, unknown> = {},
    requestId?: string
  ) {
    super(message);
    this.status = status;
    this.code = code;
    this.details = details;
    this.requestId = requestId;
  }
}

const CSRF_COOKIE_NAME = "nexora_csrf";

// Keep short-lived access tokens exclusively in memory; refresh tokens remain inside HttpOnly cookies.
let inMemoryAccessToken: string | null = null;

export function getCookieValue(name: string): string | null {
  if (typeof document === "undefined") return null;
  const prefix = `${encodeURIComponent(name)}=`;
  const parts = document.cookie.split(";");
  for (const part of parts) {
    const trimmed = part.trim();
    if (trimmed.startsWith(prefix)) {
      return decodeURIComponent(trimmed.slice(prefix.length));
    }
  }
  return null;
}

export function getAccessToken(): string | null {
  return inMemoryAccessToken;
}

export function setAccessToken(accessToken: string | null): void {
  inMemoryAccessToken = accessToken;
}

export function clearSessionState(): void {
  inMemoryAccessToken = null;
}

let refreshPromise: Promise<string | null> | null = null;

async function executeRefreshCall(): Promise<string | null> {
  const csrf = getCookieValue(CSRF_COOKIE_NAME);
  if (!csrf) return null;
  try {
    const resp = await fetch(`${API_BASE}/auth/refresh`, {
      method: "POST",
      credentials: "include",
      headers: {
        "Content-Type": "application/json",
        "X-CSRF-Token": csrf,
      },
      body: JSON.stringify({}),
    });
    if (!resp.ok) {
      clearSessionState();
      return null;
    }
    const data = await resp.json();
    setAccessToken(data.access_token as string);
    broadcastAuthEvent("SESSION_UPDATED");
    return data.access_token as string;
  } catch {
    return null;
  }
}

export async function attemptTokenRefresh(): Promise<string | null> {
  if (refreshPromise) return refreshPromise;

  refreshPromise = (async () => {
    try {
      if (typeof navigator !== "undefined" && navigator.locks?.request) {
        return await navigator.locks.request("nexora-auth-refresh", () => executeRefreshCall());
      }
      return await executeRefreshCall();
    } finally {
      refreshPromise = null;
    }
  })();

  return refreshPromise;
}

export async function apiRequest<T>(
  path: string,
  options: {
    method?: string;
    body?: unknown;
    idempotencyKey?: string;
    stepUpToken?: string;
    transactionPin?: string;
    timeoutMs?: number;
    skipAuth?: boolean;
  } = {}
): Promise<T> {
  const {
    method = "GET",
    body,
    idempotencyKey,
    stepUpToken,
    transactionPin,
    timeoutMs = 20_000,
    skipAuth = false,
  } = options;

  if (typeof navigator !== "undefined" && navigator.onLine === false) {
    throw new ApiError(
      0,
      "NETWORK_OFFLINE",
      idempotencyKey
        ? "You are offline. Keep this duplicate-protection key and retry once connected to avoid duplicate charges."
        : "You appear to be offline. Reconnect to the internet and try again."
    );
  }

  const buildHeaders = (token: string | null): HeadersInit => {
    const h: Record<string, string> = { "Content-Type": "application/json" };
    if (!skipAuth && token) h["Authorization"] = `Bearer ${token}`;
    if (idempotencyKey) h["Idempotency-Key"] = idempotencyKey;
    if (stepUpToken) h["X-Step-Up-Token"] = stepUpToken;
    if (transactionPin) h["X-Transaction-PIN"] = transactionPin;
    const csrf = getCookieValue(CSRF_COOKIE_NAME);
    if (csrf) h["X-CSRF-Token"] = csrf;
    return h;
  };

  const executeFetch = async (token: string | null): Promise<Response> => {
    const controller = new AbortController();
    const timer = window.setTimeout(() => controller.abort(), timeoutMs);
    try {
      return await fetch(`${API_BASE}${path}`, {
        method,
        credentials: "include",
        headers: buildHeaders(token),
        body: body !== undefined ? JSON.stringify(body) : undefined,
        signal: controller.signal,
      });
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") {
        throw new ApiError(
          408,
          "REQUEST_TIMEOUT",
          idempotencyKey
            ? "Request timed out. Retry safely with the same key — NexaPay protects against double charges."
            : "Request timed out. Please try again."
        );
      }
      throw new ApiError(
        0,
        "NETWORK_ERROR",
        idempotencyKey
          ? "Network interrupted. Retry safely with the same key to confirm without double-charging."
          : "Network error communicating with NexaPay API."
      );
    } finally {
      window.clearTimeout(timer);
    }
  };

  let resp = await executeFetch(inMemoryAccessToken);
  if (method === "GET" && (resp.status === 502 || resp.status === 503 || resp.status === 504)) {
    await new Promise((r) => window.setTimeout(r, 350));
    resp = await executeFetch(inMemoryAccessToken);
  }

  if (resp.status === 401 && !skipAuth) {
    const newAccess = await attemptTokenRefresh();
    if (newAccess) {
      resp = await executeFetch(newAccess);
    }
  }

  if (!resp.ok) {
    let parsed: { error?: { code?: string; message?: string; details?: Record<string, unknown>; request_id?: string } } = {};
    try {
      parsed = await resp.json();
    } catch {
      parsed = {};
    }
    const err = parsed.error;
    throw new ApiError(
      resp.status,
      err?.code || `HTTP_${resp.status}`,
      err?.message || `Request failed with status ${resp.status}`,
      err?.details || {},
      err?.request_id
    );
  }

  const contentType = resp.headers.get("content-type") || "";
  if (contentType.includes("application/json")) {
    return (await resp.json()) as T;
  }
  return (await resp.text()) as unknown as T;
}

export async function downloadProtectedFile(path: string, filename: string) {
  const fetchFile = (token: string | null) =>
    fetch(`${API_BASE}${path}`, {
      credentials: "include",
      headers: token ? { Authorization: `Bearer ${token}` } : {},
    });

  let resp = await fetchFile(inMemoryAccessToken);
  if (resp.status === 401) {
    const newAccess = await attemptTokenRefresh();
    if (newAccess) {
      resp = await fetchFile(newAccess);
    }
  }
  if (!resp.ok) {
    throw new ApiError(resp.status, "DOWNLOAD_FAILED", `Could not download file (HTTP ${resp.status}).`);
  }
  const blob = await resp.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

export function newIdempotencyKey(): string {
  return crypto.randomUUID ? crypto.randomUUID() : `idem-${Date.now()}-${Math.random().toString(16).slice(2)}`;
}
