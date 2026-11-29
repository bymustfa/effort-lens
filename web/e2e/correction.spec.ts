import { readFileSync } from "node:fs";

import { expect, test } from "@playwright/test";

import { signIn } from "./fixtures/api";
import { state } from "./fixtures/env";

const NOTE = "e2e: customer waited on hold twice";
const NEW_SCORE = 6.5;

test.describe("correcting a score", () => {
  test("a lead corrects a decision opened from a direct link", async ({ page, context }) => {
    const { correctionDecisionId: id } = state();
    await signIn(context, "lead");

    // The link a Slack alert carries: /decisions/<id>.
    await page.goto(`/decisions/${id}`);
    await expect(page.getByRole("heading", { name: `Decision #${id}` })).toBeVisible();
    await expect(page.getByText("Nobody corrected this score.")).toBeVisible();

    await page.getByLabel(/New score/).fill(String(NEW_SCORE));
    await page.getByLabel(/Note \(optional\)/).fill(NOTE);
    await page.getByRole("button", { name: "Save correction" }).click();
    const dialog = page.getByRole("dialog");
    await expect(dialog).toContainText(`new score ${NEW_SCORE}`);
    await dialog.getByRole("button", { name: "Save correction" }).click();

    await expect(page.getByRole("status")).toHaveText("Correction saved.");
    await expect(page.getByText(NOTE)).toBeVisible();
    await expect(page.getByText(/to 6\.5 by E2E lead \(E2E-lead\) \(web\)/)).toBeVisible();

    const res = await context.request.get(`/api/v1/decisions/${id}`);
    expect(res.ok()).toBe(true);
    const detail = (await res.json()) as {
      corrections: { new_score: number; note: string | null; origin: string; corrected_by: string }[];
    };
    expect(detail.corrections).toHaveLength(1);
    expect(detail.corrections[0]).toMatchObject({
      new_score: NEW_SCORE,
      note: NOTE,
      origin: "web",
      corrected_by: "E2E lead (E2E-lead)",
    });
  });

  test("the correction is written back to the file source", async ({ context }) => {
    const { correctionDecisionId: id, writes } = state();
    await signIn(context, "lead");
    const res = await context.request.get(`/api/v1/decisions/${id}`);
    const { decision } = (await res.json()) as { decision: { ticket_id: string } };
    const written = readFileSync(writes, "utf-8")
      .split("\n")
      .filter(Boolean)
      .map((line) => JSON.parse(line) as { type: string; ticket_id: string; new_score: number })
      .filter((record) => record.type === "correction");
    expect(written).toContainEqual(expect.objectContaining({ ticket_id: decision.ticket_id, new_score: NEW_SCORE }));
  });

  test("a correction needs a CSRF header", async ({ context }) => {
    await signIn(context, "lead");
    const res = await context.request.post(`/api/v1/corrections/decisions/${state().correctionDecisionId}`, {
      data: { score: 3, confirm: false },
    });
    expect(res.status()).toBe(403);
  });
});
