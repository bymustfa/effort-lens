import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { api, type Schemas } from "@/api/client";

import { histogram } from "./histogram";
import Page from "./index";

const decision = (over: Partial<Schemas["DecisionSummary"]> = {}): Schemas["DecisionSummary"] => ({
  id: 7,
  ticket_id: "1042",
  ces: 6.5,
  category: "billing",
  business_impact: "blocked",
  confidence: 0.9,
  uncertain: false,
  status: "scored",
  mode: "live",
  model: "m",
  prompt_version: "v1",
  reason: null,
  escalation_reason: "threshold",
  cost_usd: 0.001,
  written_to_source: true,
  created_at: "2026-11-02T09:00:00Z",
  ...over,
});

const overview: Schemas["Overview"] = {
  days: 7,
  since: "2026-10-26T00:00:00Z",
  mode: "live",
  threshold: 5,
  scored: 12,
  unscored: 1,
  high_effort: 3,
  uncertain: 2,
  alerts_sent: 2,
  cost_usd: 0.05,
  avg_latency_ms: 420,
  by_category: { billing: 4 },
  by_impact: { blocked: 1 },
  category_by_impact: [{ category: "billing", business_impact: "blocked", count: 4 }],
  trend: [{ day: "2026-11-01", scored: 5, high_effort: 1, avg_ces: 3.2 }],
  top_open: [decision()],
  corrected_alert_share: 0.5,
  avg_correction_delta: -0.5,
  corrections: 1,
};

const distribution: Schemas["ScoreDistribution"] = { days: 7, threshold: 5, ces: [2, 5.5, 6.5], corrections: [] };

beforeEach(() => {
  vi.spyOn(api, "GET").mockImplementation(((path: string) =>
    Promise.resolve({
      data: path.endsWith("overview") ? overview : distribution,
      response: new Response(null, { status: 200 }),
    })) as never);
});
afterEach(() => vi.restoreAllMocks());

function renderPage() {
  return render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter initialEntries={["/"]}>
        <Routes>
          <Route path="/" element={<Page />} />
          <Route path="/decisions/:id" element={<p>detail page</p>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

it("bins raw scores in half steps", () => {
  const bins = histogram([1, 1.4, 2, 7]);
  expect(bins[0]?.count).toBe(2);
  expect(bins[2]?.count).toBe(1);
  expect(bins.at(-1)?.count).toBe(1);
});

it("shows the window's numbers and opens a decision from the top list", async () => {
  renderPage();
  expect(await screen.findByText("High effort")).toBeInTheDocument();
  expect(screen.getByText("12")).toBeInTheDocument();
  expect(api.GET).toHaveBeenCalledWith("/api/v1/stats/overview", { params: { query: { days: 7 } } });
  await userEvent.click(await screen.findByText("1042"));
  await waitFor(() => expect(screen.getByText("detail page")).toBeInTheDocument());
});
