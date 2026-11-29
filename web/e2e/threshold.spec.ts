import { expect, test, type APIRequestContext } from "@playwright/test";

import { CSRF, getSettings, listDecisions, signIn, type Decision } from "./fixtures/api";
import { runWorkerPass, state } from "./fixtures/env";

// The escalation block as it was before the test, to put back afterwards.
let original: Record<string, unknown> | undefined;

async function escalation(request: APIRequestContext): Promise<Record<string, unknown>> {
  const res = await request.get("/api/v1/settings");
  return ((await res.json()) as { effective: { escalation: Record<string, unknown> } }).effective.escalation;
}

test.describe("escalation threshold", () => {
  test.afterAll(async ({ playwright }) => {
    if (!original) return;
    const api = await playwright.request.newContext({ baseURL: process.env.EFFORTLENS_URL ?? "http://127.0.0.1:8765" });
    await signIn(api, "admin");
    const { version } = await getSettings(api);
    await api.put("/api/v1/settings", { headers: CSRF, data: { version, escalation: original } });
    await api.dispose();
  });

  test("an admin lowers the threshold, simulates it, saves it, and a rescore uses it", async ({ page, context }) => {
    const ticket = state().thresholdTicketId;
    await signIn(context, "admin");
    original = await escalation(context.request);

    const [first] = await listDecisions(context.request, { ticket_id: ticket });
    const score = first.ces ?? 0;
    expect(score).toBeLessThan(original.threshold as number);
    expect(first.escalation_reason).toBe("below_threshold");
    // A little under the score, so a rescore that differs in the last digit still clears it.
    const threshold = Math.round((score - 0.25) * 100) / 100;

    await page.goto("/settings");
    await page.getByLabel("Alert threshold").fill(String(threshold));

    await page.getByRole("button", { name: "Simulate" }).click();
    await expect(page.getByText(/Replayed \d+ scored decisions/)).toBeVisible();
    const newly = page.getByText("Newly alerting", { exact: true }).locator("xpath=following-sibling::dd");
    await expect(newly).not.toHaveText("0");

    await page.getByRole("button", { name: "Save", exact: true }).click();
    await expect(page.getByText("Settings saved.")).toBeVisible();
    expect((await escalation(context.request)).threshold).toBe(threshold);

    // Rescore from the decision page, then let one worker pass pick the job up.
    await page.goto(`/decisions/${first.id}`);
    await page.getByRole("button", { name: "Rescore" }).click();
    await expect(page.getByRole("status")).toHaveText("Rescore queued.");
    expect(runWorkerPass()).toContain("processed 1 job");

    const all = await listDecisions(context.request, { ticket_id: ticket, all: true });
    const latest: Decision = all.reduce((a, b) => (b.id > a.id ? b : a));
    expect(latest.id).toBeGreaterThan(first.id);
    expect(latest.ces).toBeGreaterThanOrEqual(threshold);
    expect(latest.escalation_reason).toBe("threshold");

    await page.goto(`/decisions/${latest.id}`);
    await expect(page.getByText("Score reached the threshold")).toBeVisible();
    const detail = (await (await context.request.get(`/api/v1/decisions/${latest.id}`)).json()) as { threshold: number };
    expect(detail.threshold).toBe(threshold);
  });
});
