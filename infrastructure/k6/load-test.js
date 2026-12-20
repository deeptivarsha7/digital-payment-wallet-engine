import http from "k6/http";
import { check, sleep } from "k6";

export const options = {
  stages: [
    { duration: "10s", target: 10 },
    { duration: "20s", target: 25 },
    { duration: "10s", target: 0 },
  ],
  thresholds: {
    http_req_failed: ["rate<0.01"],
    http_req_duration: ["p(95)<500"],
  },
};

const BASE_URL = __ENV.NEXORA_API_URL || "http://localhost:8000/api/v1";

export default function () {
  const health = http.get(`${BASE_URL.replace("/api/v1", "")}/health`);
  check(health, { "health 200": (r) => r.status === 200 });
  sleep(0.5);
}
