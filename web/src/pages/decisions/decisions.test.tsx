import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { api, type Schemas } from "@/api/client";

import { filtersFromParams } from "./filters";
import Page from "./index";

const row = (id: number, ticket: string): Schemas["DecisionSummary"] => ({
  id,
  ticket_id: ticket,
  ces: 6,
  category: "billing",
  business_impact: "blocked",
  confidence: 0.8,
  uncertain: false,
  status: "scored",
  mode: "live",
  model: "m",
  prompt_version: "v1",
  reason: null,
  escalation_reason: "threshold",
  cost_usd: null,
  written_to_source: true,
  created_at: "2026-11-02T09:00:00Z",
});

const get = vi.fn();

beforeEach(() => {
  get.mockReset();
  get.mockImplementation((path: string, init: { params: { query: { cursor?: string } } }) => {
    const data =
      path === "/api/v1/stats/overview"
        ? { threshold: 5 }
        : init.params.query.cursor
          ? { items: [row(2, "2002")], next_cursor: null }
          : { items: [row(1, "1001")], next_cursor: "abc" };
    return Promise.resolve({ data, response: new Response(null, { status: 200 }) });
  });
  vi.spyOn(api, "GET").mockImplementation(get as never);
});
afterEach(() => vi.restoreAllMocks());

function renderPage(url: string) {
  return render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter initialEntries={[url]}>
        <Routes>
          <Route path="/decisions" element={<Page />} />
          <Route path="/decisions/:id" element={<p>detail page</p>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

it("reads filters from the URL", () => {
  const query = filtersFromParams(new URLSearchParams("category=billing&min_ces=5&uncertain=true&all=true&bogus=1"));
  expect(query).toEqual({ category: "billing", min_ces: 5, uncertain: true, all: true });
});

it("sends a date range that includes the whole last day", () => {
  const query = filtersFromParams(new URLSearchParams("since=2026-11-01&until=2026-11-02"));
  expect(query.since).toBe(new Date("2026-11-01T00:00:00").toISOString());
  expect(query.until).toBe(new Date("2026-11-02T23:59:59.999").toISOString());
  expect(filtersFromParams(new URLSearchParams("until=2026-11-02T10:00:00Z")).until).toBe("2026-11-02T10:00:00Z");
});

it("sends the URL filters, pages by cursor and opens a row", async () => {
  renderPage("/decisions?category=billing");
  expect(await screen.findByText("1001")).toBeInTheDocument();
  expect(get).toHaveBeenCalledWith(
    "/api/v1/decisions",
    expect.objectContaining({ params: { query: expect.objectContaining({ category: "billing", limit: 50 }) } }),
  );
  expect(screen.getByRole("link", { name: "Export CSV" })).toHaveAttribute(
    "href",
    "/api/v1/decisions/export.csv?category=billing",
  );

  await userEvent.click(screen.getByRole("button", { name: "Load more" }));
  expect(await screen.findByText("2002")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Load more" })).not.toBeInTheDocument();

  await userEvent.click(screen.getByText("1001"));
  await waitFor(() => expect(screen.getByText("detail page")).toBeInTheDocument());
});
