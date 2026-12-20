import { expect, test } from "@playwright/test";

test.describe("NexaPay end-to-end browser workflows", () => {
  test("registers users, maintains cookie session across reload, creates wallet, funds, transfers, rejects overdraft, withdraws, and signs out", async ({
    page,
    request,
  }) => {
    const suffix = Date.now().toString().slice(-6);
    const senderEmail = `e2e.sender.${suffix}@nexora.dev`;
    const senderPhone = `+919840${suffix}`;
    const recipientEmail = `e2e.recip.${suffix}@nexora.dev`;
    const recipientPhone = `+919850${suffix}`;
    const pw = "StrongPass@2026";

    // Seed recipient via API so we have a valid destination wallet for P2P transfer
    const regRecip = await request.post("/api/v1/auth/register", {
      data: {
        email: recipientEmail,
        phone: recipientPhone,
        full_name: "E2E Recipient",
        password: pw,
        currency: "INR",
      },
    });
    expect(regRecip.status()).toBe(201);

    // 1. Register Customer A via browser UI
    await page.goto("/auth/register");
    await page.getByPlaceholder("Alex Mercer").fill("E2E Sender");
    await page.getByPlaceholder("name@company.com").fill(senderEmail);
    await page.getByPlaceholder("+919876543210").fill(senderPhone);
    await page.getByPlaceholder("Create a strong password").fill(pw);
    await page.getByPlaceholder("Re-enter your password").fill(pw);
    await page.getByRole("button", { name: "Create Free Wallet" }).click();

    await expect(page).toHaveURL(/\/dashboard/);

    // Verify access/refresh tokens are NEVER written to localStorage
    const lsLen = await page.evaluate(() => window.localStorage.length);
    expect(lsLen).toBe(0);

    // 2. Reload page and verify HttpOnly refresh cookie + X-CSRF-Token restores session seamlessly
    await page.reload();
    await expect(page).toHaveURL(/\/dashboard/);
    await expect(page.locator("aside")).toContainText("E2E Sender");

    // 3. Create multi-currency USD wallet
    await page.getByRole("link", { name: "Wallets & Limits" }).click();
    await expect(page).toHaveURL(/\/wallets/);
    await page.getByRole("button", { name: "Create Currency Wallet" }).click();
    await expect(page.locator(".alert-success")).toContainText("Created USD wallet");

    // 4. Add Money: first test strict monetary validation rejection, then fund INR 500
    await page.getByRole("link", { name: "Add Money" }).click();
    await expect(page).toHaveURL(/\/add-money/);
    const fundAmountInput = page.locator('input[type="number"]');
    await fundAmountInput.fill("10.123");
    await page.evaluate(() => {
      const form = document.querySelector("form");
      if (form) form.noValidate = true;
    });
    await page.getByRole("button", { name: "Add Funds to Wallet" }).click();
    await expect(page.locator(".alert-error")).toContainText(/decimal places/i);

    await fundAmountInput.fill("500");
    await page.getByRole("button", { name: "Add Funds to Wallet" }).click();
    await expect(page.locator(".alert-success")).toContainText("SUCCEEDED");

    // 5. P2P Transfer + Duplicate Idempotency Replay + Overdraft Rejection
    await page.getByRole("link", { name: "Send Money" }).click();
    await expect(page).toHaveURL(/\/send/);
    await page.getByPlaceholder("recipient@example.com").fill(recipientEmail);
    await page.locator('input[type="number"]').fill("150");
    await page.getByRole("button", { name: "Send Money" }).click();
    await expect(page.locator(".alert-success")).toContainText("Transfer Succeeded");

    // Same idempotency key replay triggers idempotent replay notice cleanly without double-debiting
    await page.getByRole("button", { name: "Test Duplicate Protection" }).click();
    await expect(page.locator(".alert-success")).toContainText("Duplicate Retry Blocked");

    // Rotate key and attempt overdraft (1000 > 350 remaining)
    await page.getByRole("button", { name: "Rotate Key" }).click();
    await page.locator('input[type="number"]').fill("1000");
    await page.getByRole("button", { name: "Send Money" }).click();
    await expect(page.locator(".alert-error")).toContainText(/insufficient/i);

    // 6. Withdrawal flow
    await page.getByRole("link", { name: "Withdraw" }).click();
    await expect(page).toHaveURL(/\/withdraw/);
    await page.locator('input[type="number"]').fill("100");
    await page.getByRole("button", { name: "Withdraw to Bank" }).click();
    await expect(page.locator(".alert-success")).toContainText("SUCCEEDED");
    await expect(page.locator(".alert-success")).toContainText("CAPTURED");

    // 7. Sign out revokes session and redirects away from protected routes
    await page.getByRole("button", { name: "Sign Out" }).click();
    await expect(page).toHaveURL(/\/auth\/login|\/$/);
    await page.goto("/dashboard");
    await expect(page).toHaveURL(/\/auth\/login/);
  });
});
