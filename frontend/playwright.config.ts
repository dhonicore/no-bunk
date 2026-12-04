import { defineConfig, devices } from "@playwright/test";

// Seeded-user e2e (unmeasured flows: dashboard, record/undo, target switch).
// Setup: run backend/scripts/seed_e2e_user.py, then set E2E_* env vars.
// Login is via session token (no Google OAuth in CI): global setup signs in
// with email+password through Supabase Auth and stores storageState.
export default defineConfig({
  testDir: "./e2e",
  fullyParallel: false,
  retries: process.env.CI ? 1 : 0,
  use: {
    baseURL: process.env.E2E_BASE_URL ?? "http://127.0.0.1:5173",
    trace: "on-first-retry",
  },
  projects: [{ name: "mobile-390", use: { ...devices["Pixel 5"] } }],
  webServer: undefined, // CI starts frontend + backend explicitly.
});
