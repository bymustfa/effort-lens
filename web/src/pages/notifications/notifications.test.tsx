import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";

import { mockGet, renderPage, result } from "@/test/human";

import Page from "./index";

const row = {
  id: 1,
  decision_id: 7,
  ticket_id: "T-7",
  channel: "#support-leads",
  message_ref: "C1:1",
  score: 6.5,
  reason: "threshold",
  created_at: "2026-11-01T10:00:00Z",
};

afterEach(() => {
  vi.restoreAllMocks();
});

it("lists notifications with a link to the decision", async () => {
  mockGet({ "/api/v1/notifications": result({ items: [row], next_cursor: null }) });
  renderPage(<Page />);
  const link = await screen.findByRole("link", { name: "#T-7" });
  expect(link).toHaveAttribute("href", "/decisions/7");
  expect(screen.getByText("#support-leads")).toBeInTheDocument();
  expect(screen.getByText("Above threshold")).toBeInTheDocument();
});

it("sends the filters, with dates as ISO bounds of the day", async () => {
  const get = mockGet({ "/api/v1/notifications": result({ items: [row], next_cursor: null }) });
  const user = userEvent.setup();
  renderPage(<Page />);
  await screen.findByText("#T-7");
  await user.type(screen.getByLabelText("Ticket"), "T-7");
  await user.type(screen.getByLabelText("From"), "2026-11-01");
  await waitFor(() => {
    const query = (get.mock.calls.at(-1) as unknown as [string, { params: { query: Record<string, unknown> } }])[1]
      .params.query;
    expect(query.ticket_id).toBe("T-7");
    expect(query.from).toBe(new Date("2026-11-01T00:00:00").toISOString());
    expect(query.to).toBeUndefined();
  });
});

it("shows an empty state", async () => {
  mockGet({ "/api/v1/notifications": result({ items: [], next_cursor: null }) });
  renderPage(<Page />);
  expect(await screen.findByText("No notifications match.")).toBeInTheDocument();
});
