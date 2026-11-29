import { expect, test } from "@playwright/test";

import { CSRF, signIn } from "./fixtures/api";
import { state } from "./fixtures/env";

test("a viewer sees a decision but not the correction form", async ({ page, context }) => {
  const id = state().correctionDecisionId;
  await signIn(context, "viewer");

  await page.goto(`/decisions/${id}`);
  await expect(page.getByRole("heading", { name: `Decision #${id}` })).toBeVisible();
  await expect(page.getByText("Corrections", { exact: true })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Correct this score" })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Save correction" })).toHaveCount(0);

  // The API refuses too, not only the UI.
  const res = await context.request.post(`/api/v1/corrections/decisions/${id}`, {
    headers: CSRF,
    data: { score: 3, confirm: false },
  });
  expect(res.status()).toBe(403);
});
