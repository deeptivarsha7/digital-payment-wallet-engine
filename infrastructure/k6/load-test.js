import http from "k6/http";
import { hmac } from "k6/crypto";
import { check, sleep } from "k6";

// Configure profile via K6_PROFILE=smoke (fast CI/local) or K6_PROFILE=ladder (full 1->250 VU stress suite)
const PROFILE = (__ENV.K6_PROFILE || "smoke").toLowerCase();

const ladderStages =
  PROFILE === "ladder"
    ? [
        { duration: "10s", target: 1 },
        { duration: "15s", target: 10 },
        { duration: "20s", target: 50 },
        { duration: "20s", target: 100 },
        { duration: "25s", target: 250 },
        { duration: "15s", target: 0 },
      ]
    : [
        { duration: "8s", target: 1 },
        { duration: "10s", target: 10 },
        { duration: "15s", target: 25 },
        { duration: "8s", target: 0 },
      ];

export const options = {
  scenarios: {
    health_smoke: {
      executor: "constant-vus",
      vus: 5,
      duration: PROFILE === "ladder" ? "90s" : "30s",
      exec: "healthSmoke",
    },
    concurrency_ladder_transfers: {
      executor: "ramping-vus",
      startVUs: 1,
      stages: ladderStages,
      exec: "walletFinancialFlow",
    },
    hot_wallet_contention: {
      executor: "constant-vus",
      vus: PROFILE === "ladder" ? 25 : 8,
      duration: PROFILE === "ladder" ? "60s" : "25s",
      exec: "hotWalletFlow",
    },
    funding_withdrawal_webhook_storm: {
      executor: "constant-vus",
      vus: PROFILE === "ladder" ? 15 : 4,
      duration: PROFILE === "ladder" ? "60s" : "25s",
      exec: "fundingWithdrawalWebhookFlow",
    },
  },
  thresholds: {
    http_req_failed: ["rate<0.02"],
    http_req_duration: ["p(95)<1500"],
  },
};

const API = __ENV.NEXORA_API_URL || "http://localhost:8000/api/v1";
const ROOT = API.replace("/api/v1", "");
const WEBHOOK_SECRET = __ENV.K6_WEBHOOK_SECRET || "dev-only-provider-webhook-hmac-secret-2026";

export function setup() {
  const pw = __ENV.K6_DEMO_PASSWORD || "Demo@123456";
  const uniq = Date.now();
  const reg = (idx) => {
    const email = `k6.user${idx}.${uniq}@nexora.dev`;
    const r = http.post(
      `${API}/auth/register`,
      JSON.stringify({
        email,
        phone: `+919890${String(idx).padStart(2, "0")}${String(uniq).slice(-4)}`,
        full_name: `K6 Runner ${idx}`,
        password: pw,
        currency: "INR",
      }),
      { headers: { "Content-Type": "application/json" } }
    );
    check(r, { "k6 register 201": (res) => res.status === 201 });
    const body = r.json();
    const token = body.access_token;
    http.post(
      `${API}/funding`,
      JSON.stringify({ amount_minor: 5000000, currency: "INR", method_type: "UPI_GATEWAY", sim_mode: "SUCCESS" }),
      {
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${token}`,
          "Idempotency-Key": `k6-seed-${idx}-${uniq}`,
        },
      }
    );
    return { email, token, walletId: body.default_wallet_id };
  };
  return { users: [reg(1), reg(2), reg(3), reg(4), reg(5), reg(6)] };
}

export function healthSmoke() {
  const ready = http.get(`${ROOT}/health/ready`);
  check(ready, { "ready 200": (r) => r.status === 200 });
  sleep(0.5);
}

export function walletFinancialFlow(data) {
  const uIdx = (__VU - 1) % data.users.length;
  const recipIdx = (uIdx + 1) % data.users.length;
  const sender = data.users[uIdx];
  const recipient = data.users[recipIdx];
  const auth = {
    "Content-Type": "application/json",
    Authorization: `Bearer ${sender.token}`,
  };

  const wRes = http.get(`${API}/wallets`, { headers: auth });
  check(wRes, { "wallet list 200": (r) => r.status === 200 });

  const idem = `k6-${__VU}-${__ITER}-${Date.now()}`;
  const payload = JSON.stringify({
    recipient_email: recipient.email,
    source_wallet_id: sender.walletId,
    amount_minor: 100,
    currency: "INR",
    description: "k6 ladder P2P transfer",
  });
  const t1 = http.post(`${API}/transfers`, payload, {
    headers: { ...auth, "Idempotency-Key": idem },
  });
  check(t1, { "transfer 201 or 429 or 503": (r) => [201, 429, 503].includes(r.status) });

  if (t1.status === 201) {
    const replay = http.post(`${API}/transfers`, payload, {
      headers: { ...auth, "Idempotency-Key": idem },
    });
    check(replay, {
      "idempotent replay 201": (r) => r.status === 201 && r.json("idempotent_replay") === true,
    });
  }
  sleep(0.15);
}

export function hotWalletFlow(data) {
  // All concurrent VUs send from rotating peers into one shared hot wallet (data.users[0])
  const senderIdx = 1 + ((__VU + __ITER) % (data.users.length - 1));
  const sender = data.users[senderIdx];
  const hotTarget = data.users[0];
  const idem = `k6-hot-${__VU}-${__ITER}-${Date.now()}`;
  const res = http.post(
    `${API}/transfers`,
    JSON.stringify({
      recipient_email: hotTarget.email,
      source_wallet_id: sender.walletId,
      amount_minor: 100,
      currency: "INR",
      description: "k6 hot-wallet contention",
    }),
    {
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${sender.token}`,
        "Idempotency-Key": idem,
      },
    }
  );
  check(res, { "hot-wallet transfer valid outcome": (r) => [201, 409, 429, 503].includes(r.status) });
  sleep(0.1);
}

export function fundingWithdrawalWebhookFlow(data) {
  const actor = data.users[(__VU - 1) % data.users.length];
  const auth = {
    "Content-Type": "application/json",
    Authorization: `Bearer ${actor.token}`,
  };

  const fund = http.post(
    `${API}/funding`,
    JSON.stringify({
      amount_minor: 2000,
      currency: "INR",
      method_type: "BANK_ACCOUNT",
      sim_mode: "DELAYED",
    }),
    { headers: { ...auth, "Idempotency-Key": `k6-fund-${__VU}-${__ITER}` } }
  );
  check(fund, { "funding created or throttled": (r) => [201, 429].includes(r.status) });

  if (fund.status === 201) {
    const provRef = fund.json("provider_reference");
    const ts = String(Math.floor(Date.now() / 1000));
    const whPayload = JSON.stringify({
      provider_event_id: `k6-evt-${__VU}-${__ITER}-${Date.now()}`,
      provider_reference: provRef,
      event_type: "FUNDING_SUCCEEDED",
      operation_type: "FUNDING",
      amount_minor: 2000,
      currency: "INR",
      status: "SUCCEEDED",
    });
    const sig = hmac("sha256", WEBHOOK_SECRET, `${ts}.${whPayload}`, "hex");
    const whHeaders = {
      "Content-Type": "application/json",
      "X-Nexora-Timestamp": ts,
      "X-Nexora-Signature": sig,
    };
    const w1 = http.post(`${API}/webhooks/provider`, whPayload, { headers: whHeaders });
    const w2 = http.post(`${API}/webhooks/provider`, whPayload, { headers: whHeaders });
    check(w1, { "webhook 200": (r) => r.status === 200 });
    check(w2, { "duplicate webhook ignored": (r) => r.status === 200 && r.json("status") === "DUPLICATE_IGNORED" });
  }

  const wd = http.post(
    `${API}/withdrawals`,
    JSON.stringify({ amount_minor: 500, currency: "INR", sim_mode: "TIMEOUT" }),
    { headers: { ...auth, "Idempotency-Key": `k6-wd-${__VU}-${__ITER}` } }
  );
  check(wd, { "withdrawal initiated or limited": (r) => [201, 403, 409, 429].includes(r.status) });
  sleep(0.2);
}
