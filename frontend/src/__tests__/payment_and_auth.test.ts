// @vitest-environment jsdom
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError, apiRequest, clearSessionState, getAccessToken, setAccessToken } from "../services/api";
import { formatMinorSimple, toMinor } from "../utils/currency";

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
});
