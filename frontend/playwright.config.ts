import { defineConfig } from "@playwright/test";

export default defineConfig({
  testDir: "./e2e",
  timeout: 60_000,
  expect: {
    timeout: 12_000,
  },
  retries: 0,
  use: {
    baseURL: process.env.E2E_BASE_URL || "http://127.0.0.1:5174",
    channel: process.env.CI ? "chromium" : "msedge",
    headless: true,
    trace: "retain-on-failure",
  },
});
