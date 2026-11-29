import { defineConfig } from "@playwright/test";

// Expects `EFFORTLENS_DEV_LOGIN=1 effortlens serve` with a built web/dist on :8000.
export default defineConfig({
  testDir: "./e2e",
  use: { baseURL: process.env.EFFORTLENS_URL ?? "http://127.0.0.1:8000" },
  reporter: process.env.CI ? "github" : "list",
});
