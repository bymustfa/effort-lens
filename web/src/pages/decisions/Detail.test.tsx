import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { api, type Schemas } from "@/api/client";

import DecisionDetail from "./Detail";

const role = vi.hoisted(() => ({ value: "viewer" }));
vi.mock("@/auth", () => ({
  useMe: () => ({ data: { mode: "live", user: { role: role.value } } }),
}));
vi.mock("./DecisionActions", () => ({
  DecisionActions: ({ decision }: { decision: { id: number } }) => <p>actions for {decision.id}</p>,
}));

const summary = (id: number, ces: number): Schemas["DecisionSummary"] => ({
  id,
  ticket_id: "1042",
  ces,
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
  cost_usd: 0.002,
  written_to_source: true,
  created_at: "2026-11-02T09:00:00Z",
});

const detail: Schemas["DecisionDetail"] = {
  decision: summary(7, 7),
  latency_ms: 300,
  error: null,
  threshold: 5,
  current_mode: "live",
  breakdown: [
    { key: "customer_messages", label: "Customer messages", points: 2 },
    { key: "transfers", label: "Transfers", points: 0 },
  ],
  uncapped_score: 8.5,
  signals: {
    customer_message_count: 5,
    transfer_count: 0,
    repeat_topic_30d: false,
    reopened: false,
    channel_switch: false,
    max_wait_hours: 30,
  },
  labels: {
    category: "billing",
    business_impact: "blocked",
    frustration: 2,
    customer_repeating_info: true,
    confidence: 0.9,
    reason: "Charged twice",
  },
  other_decisions: [summary(3, 4)],
  corrections: [],
  notifications: [],
};

const history = {
  ticket_id: "1042",
  subject: "Refund [EMAIL]",
  status: "open",
  created_at: "2026-11-01T09:00:00Z",
  url: "https://example.zendesk.com/agent/tickets/1042",
  comments: [
    { id: "c1", author_role: "customer", body: "Mail me at [EMAIL]", created_at: "2026-11-01T09:00:00Z", public: true },
  ],
};

const get = vi.fn();

beforeEach(() => {
  role.value = "viewer";
  get.mockReset();
  get.mockImplementation((path: string) =>
    Promise.resolve({
      data: path.includes("history") ? history : detail,
      response: new Response(null, { status: 200 }),
    }),
  );
  vi.spyOn(api, "GET").mockImplementation(get as never);
});
afterEach(() => vi.restoreAllMocks());

function renderPage() {
  return render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter initialEntries={["/decisions/7"]}>
        <Routes>
          <Route path="/decisions/:id" element={<DecisionDetail />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

it("shows the breakdown, masked history and other decisions without edit controls for a viewer", async () => {
  renderPage();
  expect(await screen.findAllByTestId("breakdown-row")).toHaveLength(2);
  expect(screen.getByText("Capped at 7")).toBeInTheDocument();
  expect(await screen.findByText("Mail me at [EMAIL]")).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "#3" })).toHaveAttribute("href", "/decisions/3");
  expect(screen.queryByText("actions for 7")).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Show unmasked" })).not.toBeInTheDocument();
});

it("gives leads the actions", async () => {
  role.value = "lead";
  renderPage();
  expect(await screen.findByText("actions for 7")).toBeInTheDocument();
});

it("asks admins to confirm before loading the unmasked history", async () => {
  role.value = "admin";
  renderPage();
  await userEvent.click(await screen.findByRole("button", { name: "Show unmasked" }));
  expect(get).not.toHaveBeenCalledWith(
    "/api/v1/tickets/{ticket_id}/history",
    expect.objectContaining({ params: expect.objectContaining({ query: { unmasked: true } }) }),
  );
  await userEvent.click(screen.getAllByRole("button", { name: "Show unmasked" }).at(-1) as HTMLElement);
  await waitFor(() =>
    expect(get).toHaveBeenCalledWith(
      "/api/v1/tickets/{ticket_id}/history",
      expect.objectContaining({ params: expect.objectContaining({ query: { unmasked: true } }) }),
    ),
  );
});
