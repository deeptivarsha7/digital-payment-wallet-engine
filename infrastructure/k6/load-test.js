import http from "k6/http";
import { check, sleep } from "k6";

export const options = {
  scenarios: {
    health_smoke: {
      executor: "constant-vus",
      vus: 5,
      duration: "20s",
      exec: "healthSmoke",
    },
    wallet_transfers_load: {
      executor: "ramping-vus",
      startVUs: 2,
      stages: [
        { duration: "10s", target: 10 },
        { duration: "20s", target: 20 },
        { duration: "10s", target: 0 },
      ],
      exec: "walletFinancialFlow",
    },
  },
  thresholds: {
    http_req_failed: ["rate<0.02"],
    http_req_duration: ["p(95)<1500"],
  },
};

const API = __ENV.NEXORA_API_URL || "http://localhost:8000/api/v1";
const ROOT = API.replace("/api/v1", "");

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
  return { users: [reg(1), reg(2), reg(3), reg(4)] };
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
    description: "k6 load transfer",
  });
  const t1 = http.post(`${API}/transfers`, payload, {
    headers: { ...auth, "Idempotency-Key": idem },
  });
  check(t1, { "transfer 201 or 429": (r) => r.status === 201 || r.status === 429 });

  if (t1.status === 201) {
    const replay = http.post(`${API}/transfers`, payload, {
      headers: { ...auth, "Idempotency-Key": idem },
    });
    check(replay, {
      "idempotent replay 201": (r) => r.status === 201 && r.json("idempotent_replay") === true,
    });
  }
  sleep(0.2);
}
