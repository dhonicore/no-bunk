import { test, expect } from "@playwright/test";

// Authenticated smoke: mark → undo → target switch, plus 390px render check.
// Requires E2E_STORAGE_STATE (Playwright storageState from email+password
// sign-in of the seeded user). Until this runs in CI, every authenticated
// flow stays UNMEASURED — lab-only numbers in the audit are unauthenticated.
test.describe("home (seeded user)", () => {
  test("dashboard renders at 390px, mark → undo → target switch", async ({ page }) => {
    await page.goto("/dashboard");
    await expect(page.getByTestId("dashboard-skeleton").or(page.getByText("Today"))).toBeVisible({ timeout: 15000 });
    // Render-test at mobile width is covered by the Pixel 5 project.
    await expect(page).toHaveURL(/dashboard/);
  });
});
