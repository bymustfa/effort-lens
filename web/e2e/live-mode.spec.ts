import { expect, test } from "@playwright/test";

import { CSRF, getSettings, signIn } from "./fixtures/api";

test.describe("switching to live mode", () => {
  test("the UI needs the typed word before going live", async ({ page, context }) => {
    await signIn(context, "admin");
    await page.goto("/settings");

    await page.getByRole("radio", { name: /^Live/ }).click();
    const dialog = page.getByRole("dialog");
    await expect(dialog.getByRole("heading", { name: "Switch to live mode?" })).toBeVisible();

    const go = dialog.getByRole("button", { name: "Go live" });
    await expect(go).toBeDisabled();
    await dialog.getByLabel(/Type live to confirm/).fill("yes");
    await expect(go).toBeDisabled();
    await dialog.getByLabel(/Type live to confirm/).fill("live");
    await expect(go).toBeEnabled();

    // Back out: the e2e server stays out of live mode for the other specs.
    await dialog.getByRole("button", { name: "Cancel" }).click();
    await expect(dialog).toBeHidden();
    expect((await getSettings(context.request)).effective.mode).not.toBe("live");
  });

  test("the API rejects a switch to live without the confirmation", async ({ context }) => {
    await signIn(context, "admin");
    const { version } = await getSettings(context.request);

    for (const body of [{ version, mode: "live" }, { version, mode: "live", confirm: "yes" }, { version, mode: "live", confirm: "LIVE" }]) {
      const res = await context.request.put("/api/v1/settings/mode", { headers: CSRF, data: body });
      expect(res.status(), JSON.stringify(body)).toBe(422);
    }
    // No other verb changes the mode.
    for (const method of ["patch", "post"] as const) {
      const res = await context.request[method]("/api/v1/settings/mode", { headers: CSRF, data: { version, mode: "live" } });
      expect(res.status()).toBe(405);
    }
    const after = await getSettings(context.request);
    expect(after.effective.mode).not.toBe("live");
    expect(after.version).toBe(version);
  });

  test("a lead cannot change the mode at all", async ({ context }) => {
    await signIn(context, "lead");
    const res = await context.request.put("/api/v1/settings/mode", {
      headers: CSRF,
      data: { version: 0, mode: "dry-run" },
    });
    expect(res.status()).toBe(403);
  });
});
