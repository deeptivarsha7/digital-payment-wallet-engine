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

const STORAGE_ACCESS = "nexora_access_token";
const STORAGE_REFRESH = "nexora_refresh_token";

export function getStoredTokens() {
  return {
    accessToken: localStorage.getItem(STORAGE_ACCESS),
    refreshToken: localStorage.getItem(STORAGE_REFRESH),
  };
}

export function setStoredTokens(accessToken: string, refreshToken: string) {
  localStorage.setItem(STORAGE_ACCESS, accessToken);
  localStorage.setItem(STORAGE_REFRESH, refreshToken);
}

export function clearStoredTokens() {
  localStorage.removeItem(STORAGE_ACCESS);
  localStorage.removeItem(STORAGE_REFRESH);
}

let refreshPromise: Promise<string | null> | null = null;

async function attemptTokenRefresh(): Promise<string | null> {
  if (refreshPromise) return refreshPromise;
  const { refreshToken } = getStoredTokens();
  if (!refreshToken) return null;

  refreshPromise = (async () => {
    try {
      const resp = await fetch(`${API_BASE}/auth/refresh`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ refresh_token: refreshToken }),
      });
      if (!resp.ok) {
        clearStoredTokens();
        return null;
      }
      const data = await resp.json();
      setStoredTokens(data.access_token, data.refresh_token);
      return data.access_token as string;
    } catch {
      return null;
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
    skipAuth?: boolean;
  } = {}
): Promise<T> {
  const { method = "GET", body, idempotencyKey, stepUpToken, skipAuth = false } = options;

  const buildHeaders = (token: string | null): HeadersInit => {
    const h: Record<string, string> = { "Content-Type": "application/json" };
    if (!skipAuth && token) h["Authorization"] = `Bearer ${token}`;
    if (idempotencyKey) h["Idempotency-Key"] = idempotencyKey;
    if (stepUpToken) h["X-Step-Up-Token"] = stepUpToken;
    return h;
  };

  let { accessToken } = getStoredTokens();
  let resp = await fetch(`${API_BASE}${path}`, {
    method,
    headers: buildHeaders(accessToken),
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });

  if (resp.status === 401 && !skipAuth) {
    const newAccess = await attemptTokenRefresh();
    if (newAccess) {
      resp = await fetch(`${API_BASE}${path}`, {
        method,
        headers: buildHeaders(newAccess),
        body: body !== undefined ? JSON.stringify(body) : undefined,
      });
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
  const { accessToken } = getStoredTokens();
  const resp = await fetch(`${API_BASE}${path}`, {
    headers: accessToken ? { Authorization: `Bearer ${accessToken}` } : {},
  });
  if (!resp.ok) {
    throw new ApiError(resp.status, "DOWNLOAD_FAILED", "Could not download file.");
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
