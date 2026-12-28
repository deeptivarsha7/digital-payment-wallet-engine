// @vitest-environment jsdom
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { AUTH_SYNC_CHANNEL_NAME, broadcastAuthEvent } from "../hooks/useAuthSync";
import { StatusBadge } from "../components/StatusBadge";
import { loadOrCreateIdempotencyKey, rotateIdempotencyKey } from "../utils/idempotency";
import {
  ApiError,
  apiRequest,
  clearSessionState,
  downloadProtectedFile,
  getAccessToken,
  setAccessToken,
} from "../services/api";
import { formatMinorSimple, minorToMajorInput, parseMajorToMinorStrict, stepForCurrency, toMinor } from "../utils/currency";

describe("Currency precision (decimal string minor units)", () => {
  it("converts major currency inputs deterministically without float drift", () => {
    expect(toMinor("1000.50", "INR")).toBe(100050);
    expect(toMinor("19.99", "USD")).toBe(1999);
    expect(toMinor("500", "JPY")).toBe(500);
    expect(toMinor("1.250", "BHD")).toBe(1250);
    // Rejects invalid or over-precision values
    expect(toMinor("10.123", "INR")).toBe(0);
    expect(toMinor("0", "INR")).toBe(0);
    expect(toMinor("-50", "INR")).toBe(0);
    expect(toMinor("abc", "USD")).toBe(0);
  });

  it("formats minor units cleanly per ISO precision", () => {
    expect(formatMinorSimple(500, "JPY")).toContain("500");
    expect(formatMinorSimple(1250, "BHD")).toContain("1.250");
  });

  it("throws explicit errors on invalid inputs in parseMajorToMinorStrict", () => {
    expect(parseMajorToMinorStrict("250.75", "INR")).toBe(25075);
    expect(() => parseMajorToMinorStrict("10.123", "INR")).toThrow(/decimal places/i);
    expect(() => parseMajorToMinorStrict("NaN", "USD")).toThrow(/invalid monetary format/i);
    expect(() => parseMajorToMinorStrict("10", "XYZ")).toThrow(/unsupported currency/i);
  });

  it("derives HTML input step sizes and major inputs accurately across precisions", () => {
    expect(stepForCurrency("INR")).toBe("0.01");
    expect(stepForCurrency("JPY")).toBe("1");
    expect(stepForCurrency("BHD")).toBe("0.001");
    expect(minorToMajorInput(500, "JPY")).toBe("500");
    expect(minorToMajorInput(1250, "BHD")).toBe("1.250");
    expect(minorToMajorInput(10050, "INR")).toBe("100.50");
  });
});

describe("API service memory token lifecycle, CSRF refresh & error mapping", () => {
  beforeEach(() => {
    clearSessionState();
    localStorage.clear();
    document.cookie = "nexora_csrf=csrf-tok-123; path=/";
    vi.restoreAllMocks();
  });

  it("never stores tokens in localStorage and passes idempotency/step-up headers", async () => {
    setAccessToken("mem-jwt-1");
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ transaction_id: "tx-1", status: "SUCCEEDED" }), {
        status: 201,
        headers: { "content-type": "application/json" },
      })
    );
    vi.stubGlobal("fetch", fetchMock);

    const out = await apiRequest<{ transaction_id: string }>("/transfers", {
      method: "POST",
      idempotencyKey: "idem-key-1",
      stepUpToken: "step-up-jwt",
      body: { amount_minor: 5000 },
    });

    expect(out.transaction_id).toBe("tx-1");
    expect(localStorage.length).toBe(0);
    const [, init] = fetchMock.mock.calls[0];
    expect(init.credentials).toBe("include");
    expect((init.headers as Record<string, string>)["Authorization"]).toBe("Bearer mem-jwt-1");
    expect((init.headers as Record<string, string>)["Idempotency-Key"]).toBe("idem-key-1");
    expect((init.headers as Record<string, string>)["X-Step-Up-Token"]).toBe("step-up-jwt");
  });

  it("deduplicates concurrent 401 refresh retries using CSRF cookie and fails cleanly on error", async () => {
    setAccessToken("expired-jwt");
    let refreshCalls = 0;

    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/auth/refresh")) {
        refreshCalls += 1;
        const headers = init?.headers as Record<string, string>;
        expect(headers["X-CSRF-Token"]).toBe("csrf-tok-123");
        expect(init?.credentials).toBe("include");
        return new Response(JSON.stringify({ access_token: "fresh-jwt-2" }), {
          status: 200,
          headers: { "content-type": "application/json" },
        });
      }
      const authHeader = (init?.headers as Record<string, string>)["Authorization"];
      if (authHeader === "Bearer expired-jwt") {
        return new Response(
          JSON.stringify({ error: { code: "TOKEN_EXPIRED", message: "Expired" } }),
          { status: 401, headers: { "content-type": "application/json" } }
        );
      }
      if (url.endsWith("/failing")) {
        return new Response(
          JSON.stringify({ error: { code: "DAILY_LIMIT_EXCEEDED", message: "Limit hit", request_id: "req-9" } }),
          { status: 403, headers: { "content-type": "application/json" } }
        );
      }
      return new Response(JSON.stringify({ ok: true }), {
        status: 200,
        headers: { "content-type": "application/json" },
      });
    });
    vi.stubGlobal("fetch", fetchMock);

    const [a, b] = await Promise.all([
      apiRequest<{ ok: boolean }>("/wallets"),
      apiRequest<{ ok: boolean }>("/notifications"),
    ]);
    expect(a.ok && b.ok).toBe(true);
    expect(refreshCalls).toBe(1);
    expect(getAccessToken()).toBe("fresh-jwt-2");

    await expect(apiRequest("/failing")).rejects.toMatchObject({
      status: 403,
      code: "DAILY_LIMIT_EXCEEDED",
      requestId: "req-9",
    });
    await expect(apiRequest("/failing")).rejects.toBeInstanceOf(ApiError);
  });

  it("refreshes expired access token automatically on protected file download", async () => {
    setAccessToken("expired-dl-jwt");
    vi.stubGlobal(
      "URL",
      Object.assign(URL, {
        createObjectURL: vi.fn(() => "blob:nexapay-statement"),
        revokeObjectURL: vi.fn(),
      })
    );
    const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});

    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/auth/refresh")) {
        return new Response(JSON.stringify({ access_token: "fresh-dl-jwt" }), {
          status: 200,
          headers: { "content-type": "application/json" },
        });
      }
      const auth = (init?.headers as Record<string, string>)["Authorization"];
      if (auth === "Bearer expired-dl-jwt") {
        return new Response("Unauthorized", { status: 401 });
      }
      expect(auth).toBe("Bearer fresh-dl-jwt");
      return new Response("id,amount\n1,500\n", {
        status: 200,
        headers: { "content-type": "text/csv" },
      });
    });
    vi.stubGlobal("fetch", fetchMock);

    await downloadProtectedFile("/statements/export", "statement.csv");
    expect(clickSpy).toHaveBeenCalledTimes(1);
    expect(getAccessToken()).toBe("fresh-dl-jwt");
  });
});

describe("StatusBadge explicit financial states", () => {
  it("renders distinct semantic styles for UNKNOWN, PROCESSING, PENDING, SUCCEEDED, and FAILED", () => {
    expect(renderToStaticMarkup(React.createElement(StatusBadge, { status: "SUCCEEDED" }))).toContain("badge-success");
    expect(renderToStaticMarkup(React.createElement(StatusBadge, { status: "PENDING" }))).toContain("badge-warning");
    expect(renderToStaticMarkup(React.createElement(StatusBadge, { status: "PROCESSING" }))).toContain("badge-warning");
    expect(renderToStaticMarkup(React.createElement(StatusBadge, { status: "UNKNOWN" }))).toContain("badge-warning");
    expect(renderToStaticMarkup(React.createElement(StatusBadge, { status: "FAILED" }))).toContain("badge-danger");
    expect(renderToStaticMarkup(React.createElement(StatusBadge, { status: "EXECUTED" }))).toContain("badge-success");
    expect(renderToStaticMarkup(React.createElement(StatusBadge, { status: "VERIFIED" }))).toContain("badge-success");
    expect(renderToStaticMarkup(React.createElement(StatusBadge, { status: "SIMULATED" }))).toContain("badge-info");
  });

  it("persists and explicitly rotates idempotency keys across session reloads", () => {
    window.sessionStorage.clear();
    const k1 = loadOrCreateIdempotencyKey("send-money");
    const k2 = loadOrCreateIdempotencyKey("send-money");
    expect(k2).toBe(k1);
    const k3 = rotateIdempotencyKey("send-money");
    expect(k3).not.toBe(k1);
    expect(loadOrCreateIdempotencyKey("send-money")).toBe(k3);
  });
});

describe("QR code generation library compatibility", () => {
  it("encodes NexaPay QR checkout and TOTP payloads cleanly as PNG data URIs", async () => {
    const QRCode = (await import("qrcode")).default;
    const checkoutUri = await QRCode.toDataURL("http://localhost:5173/merchants?pay=MPL-NEXORACAFE");
    const totpUri = await QRCode.toDataURL("otpauth://totp/NexaPay:user@nexora.dev?secret=JBSWY3DPEHPK3PXP&issuer=NexaPay");
    expect(checkoutUri).toMatch(/^data:image\/png;base64,/);
    expect(totpUri).toMatch(/^data:image\/png;base64,/);
  });

  it("blocks requests cleanly when offline and forwards X-Transaction-PIN header safely", async () => {
    const origOnline = navigator.onLine;
    Object.defineProperty(navigator, "onLine", { value: false, configurable: true });
    await expect(
      apiRequest("/transfers", { method: "POST", idempotencyKey: "k-offline", body: {} })
    ).rejects.toMatchObject({ code: "NETWORK_OFFLINE" });
    Object.defineProperty(navigator, "onLine", { value: origOnline, configurable: true });

    setAccessToken("mem-pin-jwt");
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ ok: true }), {
        status: 200,
        headers: { "content-type": "application/json" },
      })
    );
    vi.stubGlobal("fetch", fetchMock);
    await apiRequest("/transfers", {
      method: "POST",
      idempotencyKey: "k-pin",
      transactionPin: "492817",
      body: { amount_minor: 100 },
    });
    const [, init] = fetchMock.mock.calls[0];
    expect((init.headers as Record<string, string>)["X-Transaction-PIN"]).toBe("492817");
  });

  it("publishes cross-tab logout and session events via BroadcastChannel when available", () => {
    const postSpy = vi.fn();
    const closeSpy = vi.fn();
    class MockBroadcastChannel {
      name: string;
      constructor(name: string) {
        this.name = name;
      }
      postMessage = postSpy;
      close = closeSpy;
    }
    vi.stubGlobal("BroadcastChannel", MockBroadcastChannel);
    broadcastAuthEvent("LOGOUT");
    expect(postSpy).toHaveBeenCalledWith(expect.objectContaining({ type: "LOGOUT" }));
    expect(closeSpy).toHaveBeenCalled();
    expect(AUTH_SYNC_CHANNEL_NAME).toBe("nexora-auth-sync");
  });
});
