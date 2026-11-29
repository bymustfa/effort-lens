import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";

import { api, type Schemas } from "@/api/client";
import { me, mockGet, renderPage, result } from "@/test/human";

import Page from "./index";

const run = (over: Partial<Schemas["EvalRunSummary"]> = {}): Schemas["EvalRunSummary"] => ({
  id: 1,
  status: "done",
  dataset: "demo",
  provider: "anthropic",
  model: "model-a",
  prompt_version: "v1",
  runs: 1,
  tickets: 30,
  cost_usd: 0.12,
  error: null,
  started_by: "U1",
  created_at: "2026-11-02T09:00:00Z",
  started_at: null,
  finished_at: null,
  precision: 0.75,
  recall: 0.9,
  f1: 0.82,
  mean_latency_ms: 420,
  ...over,
});

const options: Schemas["EvalOptions"] = {
  providers: ["anthropic", "ollama"],
  default_provider: "anthropic",
  default_model: "model-a",
  default_prompt_version: "v1",
  datasets: [
    { id: "demo", tickets: 30 },
    { id: "gold", tickets: 0 },
  ],
};

const comparison: Schemas["Comparison"] = {
  shared_tickets: 30,
  disagreement_count: 1,
  runs: [1, 2].map((id) => ({
    id,
    dataset: "demo",
    provider: "anthropic",
    model: `model-${id}`,
    prompt_version: "v1",
    tickets: 30,
    scored: 30,
    precision: 0.7,
    recall: 0.9,
    f1: 0.8,
    category_accuracy: 0.95,
    spearman: 0.7,
    total_cost_usd: 0.5,
    mean_cost_usd: 0.01,
    mean_latency_ms: 400,
  })),
  disagreements: [
    {
      ticket_id: "t-9",
      gold_effort: "high",
      verdicts: [
        { run_id: 1, status: "scored", ces: 6, predicted_high: true, correct: true },
        { run_id: 2, status: "scored", ces: 2, predicted_high: false, correct: false },
      ],
    },
  ],
};

afterEach(() => vi.restoreAllMocks());

function routes(role: string, extra: Record<string, unknown> = {}) {
  return mockGet({
    "/api/v1/auth/me": me(role),
    "/api/v1/eval/runs": result({ items: [run(), run({ id: 2, model: "model-2" }), run({ id: 3, status: "pending" })], next_cursor: null }),
    "/api/v1/eval/options": result(options),
    ...extra,
  });
}

it("lists runs and compares the selected ones", async () => {
  routes("viewer", { "/api/v1/eval/compare": result(comparison) });
  renderPage(<Page />);
  await screen.findByText("#1");
  // Only finished runs can be compared.
  expect(screen.getByRole("checkbox", { name: "Select run 3 for comparison" })).toBeDisabled();
  const compare = screen.getByRole("button", { name: /Compare selected/ });
  expect(compare).toBeDisabled();
  await userEvent.click(screen.getByRole("checkbox", { name: "Select run 1 for comparison" }));
  await userEvent.click(screen.getByRole("checkbox", { name: "Select run 2 for comparison" }));
  await userEvent.click(compare);
  const panel = await screen.findByRole("region", { name: "Comparison" });
  expect(within(panel).getByText("t-9")).toBeInTheDocument();
  expect(within(panel).getByText(/1 of 30 shared tickets/)).toBeInTheDocument();
});

it("hides the new-run button from non-admins", async () => {
  routes("lead");
  renderPage(<Page />);
  await screen.findByText("#1");
  expect(screen.queryByRole("button", { name: "New run" })).not.toBeInTheDocument();
});

it("estimates first and only starts after confirmation", async () => {
  const get = routes("admin");
  const estimate: Schemas["CostEstimate"] = {
    tickets: 30,
    runs: 1,
    calls: 30,
    unit_cost_usd: 0.002,
    total_usd: 0.06,
    sample_size: 10,
  };
  const post = vi
    .spyOn(api, "POST")
    .mockResolvedValueOnce(result({ dry: true, estimate, run: null }) as never)
    .mockResolvedValueOnce(result({ dry: false, estimate, run: run({ id: 4, status: "pending" }) }) as never);
  renderPage(<Page />);
  await screen.findByText("#1");
  await waitFor(() => expect(get).toHaveBeenCalledWith("/api/v1/auth/me"));
  await userEvent.click(await screen.findByRole("button", { name: "New run" }));
  const start = await screen.findByRole("button", { name: "Start run" });
  expect(start).toBeDisabled();
  await userEvent.click(screen.getByRole("button", { name: "Estimate cost" }));
  expect(await screen.findByText(/30 tickets, 1 run\(s\): 30 model calls/)).toBeInTheDocument();
  expect(post).toHaveBeenCalledTimes(1);
  expect(post.mock.calls[0]?.[1]).toMatchObject({ body: { dry: true, dataset: "demo", runs: 1 } });

  await userEvent.click(start);
  expect(post).toHaveBeenCalledTimes(1);
  await userEvent.click(await screen.findByRole("button", { name: "Spend and start" }));
  await waitFor(() => expect(post).toHaveBeenCalledTimes(2));
  expect(post.mock.calls[1]?.[1]).toMatchObject({ body: { dry: false } });
  expect(await screen.findByText(/Run 4 started/)).toBeInTheDocument();
});
