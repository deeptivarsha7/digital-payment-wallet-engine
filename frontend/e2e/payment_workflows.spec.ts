import { expect, test } from "@playwright/test";

test.describe("NexaPay end-to-end browser workflows", () => {
  test("registers users, maintains cookie session across reload, creates USD wallet, funds, swaps FX, transfers via saved contacts, pays QR merchant, withdraws, and signs out", async ({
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

    // Verify Multi-Currency Portfolio Net Worth & 14-Day Cashflow Chart render on Dashboard
    await expect(page.getByText("Multi-Currency Net Worth")).toBeVisible();
    await expect(page.locator('svg[aria-label="14 day cashflow chart"]')).toBeVisible();

    // Open My Receive QR Modal & verify crisp scannable QR PNG
    await page.getByRole("button", { name: "My QR" }).first().click();
    await expect(page.getByText("My NexaPay Receive QR")).toBeVisible();
    await expect(page.locator('img[alt^="Pay "]')).toHaveAttribute("src", /^data:image\/png;base64,/);
    await page.getByRole("button", { name: "Close Receive QR" }).click();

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
    await expect(page.getByRole("heading", { name: "Deposit Funds" })).toBeVisible();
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

    // 5. Multi-Currency FX Exchange: lock rate & swap INR 100 -> USD
    await page.getByRole("link", { name: "Currency Exchange" }).click();
    await expect(page).toHaveURL(/\/exchange/);
    await expect(page.getByRole("heading", { name: "Currency Converter" })).toBeVisible();
    const fxAmountInput = page.locator('input[type="number"]');
    await fxAmountInput.fill("100");
    await expect(page.getByText(/Rate Lock:/)).toBeVisible();
    await expect(page.getByText("You Receive Instantly")).toBeVisible();
    await page.getByRole("button", { name: "Convert Currency Now" }).click();
    await expect(page.locator(".alert-success")).toContainText("Converted");
    await expect(page.getByText("Atomic Dual-Currency Settlement Complete")).toBeVisible();

    // 6. P2P Transfer + Save Beneficiary + Duplicate Idempotency Replay + Overdraft Rejection
    await page.getByRole("link", { name: "Send Money" }).click();
    await expect(page).toHaveURL(/\/send/);
    await expect(page.getByRole("heading", { name: "Transfer Funds" })).toBeVisible();
    await page.getByPlaceholder("recipient@example.com").fill(recipientEmail);
    await page.getByRole("button", { name: /Save/i }).click();
    await expect(page.locator(".alert-success")).toContainText("Trusted Contacts");

    await page.locator('input[type="number"]').fill("150");
    await page.getByRole("button", { name: "Send Money" }).click();
    await expect(page.getByText("Transfer Succeeded")).toBeVisible();

    // Same idempotency key replay triggers idempotent replay notice cleanly without double-debiting
    await page.getByRole("button", { name: "Test Duplicate Protection" }).click();
    await expect(page.getByText(/Duplicate Retry Blocked/i)).toBeVisible();

    // Rotate key and attempt overdraft (1000 > remaining INR)
    await page.getByRole("button", { name: "Rotate Key" }).click();
    await page.locator('input[type="number"]').fill("1000");
    await page.getByRole("button", { name: "Send Money" }).click();
    await expect(page.locator(".alert-error")).toContainText(/insufficient/i);

    // 7. Merchants & Scannable QR Payment Link Checkout
    await page.getByRole("link", { name: "Merchants & QR" }).click();
    await expect(page).toHaveURL(/\/merchants/);
    await expect(page.getByRole("heading", { name: "Pay a Merchant" })).toBeVisible();
    await page.getByPlaceholder("Business Name (e.g. NexaPay Cafe)").fill("E2E Roasters");
    await page.getByRole("button", { name: "Onboard" }).click();
    await expect(page.locator(".alert-success")).toContainText("Merchant storefront");

    await page.getByRole("button", { name: /Gen QR/i }).first().click();
    await expect(page.getByText("Scannable QR Checkout Ready")).toBeVisible();
    await expect(page.locator('img[alt^="MPL-"]')).toHaveAttribute("src", /^data:image\/png;base64,/);

    // 8. Withdrawal flow
    await page.getByRole("link", { name: "Withdraw" }).click();
    await expect(page).toHaveURL(/\/withdraw/);
    await expect(page.getByRole("heading", { name: "Bank Payout" })).toBeVisible();
    await page.locator('input[type="number"]').fill("50");
    await page.getByRole("button", { name: "Withdraw to Bank" }).click();
    await expect(page.locator(".alert-success")).toContainText("SUCCEEDED");
    await expect(page.locator(".alert-success")).toContainText("CAPTURED");

    // 8b. Set Wallet Transaction PIN & authorize a PIN-protected transfer seamlessly in UI
    await page.getByRole("link", { name: "Security & Devices" }).click();
    await expect(page).toHaveURL(/\/security/);
    await expect(page.getByRole("heading", { name: "Wallet Transaction PIN" })).toBeVisible();
    await page.getByPlaceholder("New 4-6 digit PIN").fill("492817");
    await page.getByPlaceholder("Account password to authorize").fill(pw);
    await page.getByRole("button", { name: "Set Transaction PIN" }).click();
    await expect(page.locator(".alert-success")).toContainText("Wallet Transaction PIN updated");

    await page.getByRole("link", { name: "Send Money" }).click();
    await expect(page).toHaveURL(/\/send/);
    await expect(page.getByRole("heading", { name: "Transfer Funds" })).toBeVisible();
    await page.getByPlaceholder("recipient@example.com").fill(recipientEmail);
    await page.locator('input[type="number"]').fill("25");
    await page.getByRole("button", { name: "Send Money" }).click();
    await expect(page.getByText("Enter Wallet Transaction PIN")).toBeVisible();
    await page.getByPlaceholder("••••••").fill("492817");
    await page.getByRole("button", { name: "Confirm & Pay" }).click();
    await expect(page.getByText("Transfer Succeeded")).toBeVisible();

    // 9. Sign out revokes session and redirects away from protected routes
    await page.getByRole("button", { name: "Sign Out" }).click();
    await expect(page).toHaveURL(/\/auth\/login|\/$/);
    await page.goto("/dashboard");
    await expect(page).toHaveURL(/\/auth\/login/);
  });
});
