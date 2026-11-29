import { defineConfig, devices } from "@playwright/test";

/**
 * End-to-end tests against the real server, database and worker code (fake LLM, no network).
 *
 *   cd web && npm run build && npm run e2e
 *
 * Needs: Postgres from `docker compose up -d postgres` (localhost:54329), the Python venv
 * (`uv sync`), a built web/dist and `playwright install chromium`.
 *
 * `e2e/global-setup.ts` does all the orchestration, from a clean state each run:
 *   1. drops and recreates the database `effortlens_e2e` and migrates it (dev data is untouched);
 *   2. copies data/demo/tickets.jsonl to a temp dir and writes a temp config (mode shadow, fake LLM);
 *   3. seeds decisions with `effortlens demo -c <cfg>`;
 *   4. starts `EFFORTLENS_DEV_LOGIN=1 effortlens serve -c <cfg>` on EFFORTLENS_URL
 *      (default http://127.0.0.1:8765, so a dev server on :8000 is left alone).
 * Tests that need scoring run one worker pass as a subprocess (`runWorkerPass`), no long-lived worker.
 *
 * Env overrides: EFFORTLENS_URL, E2E_DATABASE_URL (its database name must contain "e2e"),
 * EFFORTLENS_BIN, EFFORTLENS_PYTHON, E2E_CHANNEL (for example "chrome" to use an installed
 * browser instead of the one `playwright install chromium` downloads).
 */
export default defineConfig({
  testDir: "./e2e",
  // One shared database and server: tests run in order, one at a time.
  fullyParallel: false,
  workers: 1,
  globalSetup: "./e2e/global-setup.ts",
  use: { baseURL: process.env.EFFORTLENS_URL ?? "http://127.0.0.1:8765", locale: "en-US", trace: "retain-on-failure" },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"], channel: process.env.E2E_CHANNEL || undefined } }],
  reporter: process.env.CI ? "github" : "list",
});
