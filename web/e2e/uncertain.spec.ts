import { expect, test } from "@playwright/test";

import { signIn } from "./fixtures/api";
import { state } from "./fixtures/env";

interface Page {
  items: { id: number }[];
}

test("a lead resolves an uncertain ticket and it leaves the queue", async ({ page, context }) => {
  const [id] = state().uncertainDecisionIds;
  await signIn(context, "lead");

  const before = (await (await context.request.get("/api/v1/corrections/uncertain?limit=200")).json()) as Page;
  expect(before.items.map((d) => d.id)).toContain(id);

  await page.goto("/uncertain");
  const row = page.getByTestId(`uncertain-${id}`);
  await expect(row).toBeVisible();
  await row.getByRole("button", { name: "Normal", exact: true }).click();

  await expect(page.getByRole("status")).toHaveText("Saved.");
  await expect(row).toHaveCount(0);

  const after = (await (await context.request.get("/api/v1/corrections/uncertain?limit=200")).json()) as Page;
  expect(after.items.map((d) => d.id)).not.toContain(id);
  expect(after.items).toHaveLength(before.items.length - 1);

  // The decision became a web correction below the alert threshold.
  const detail = (await (await context.request.get(`/api/v1/decisions/${id}`)).json()) as {
    threshold: number;
    corrections: { origin: string; new_score: number }[];
  };
  expect(detail.corrections).toHaveLength(1);
  expect(detail.corrections[0].origin).toBe("web");
  expect(detail.corrections[0].new_score).toBeLessThan(detail.threshold);
});

test("a lead sets an explicit score on an uncertain ticket", async ({ page, context }) => {
  const id = state().uncertainDecisionIds[1];
  await signIn(context, "lead");

  await page.goto("/uncertain");
  const row = page.getByTestId(`uncertain-${id}`);
  await row.getByLabel(/Score \(1/).fill("4.5");
  await row.getByRole("button", { name: "Set score" }).click();

  await expect(row).toHaveCount(0);
  const detail = (await (await context.request.get(`/api/v1/decisions/${id}`)).json()) as {
    corrections: { new_score: number }[];
  };
  expect(detail.corrections.map((c) => c.new_score)).toEqual([4.5]);
});
