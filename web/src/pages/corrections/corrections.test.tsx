import { screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

import { me, mockGet, renderPage, result } from "@/test/human";

import Page from "./index";

const summary = { total: 3, raised: 2, lowered: 1, confirmed: 0, by_category: [], by_user: [] };
const correction = {
  id: 1,
  decision_id: 7,
  ticket_id: "T-7",
  old_score: 3,
  new_score: 6,
  corrected_by: "U9",
  origin: "web",
  note: null,
  created_at: "2026-11-01T10:00:00Z",
};
const audit = {
  id: 1,
  actor: "U1",
  action: "users.role",
  target: "5",
  before: {},
  after: {},
  created_at: "2026-11-01T10:00:00Z",
};

function routes(role: string) {
  return {
    "/api/v1/auth/me": me(role),
    "/api/v1/corrections": result({ items: [correction], next_cursor: null }),
    "/api/v1/corrections/summary": result(summary),
    "/api/v1/corrections/audit": result({ items: [audit], next_cursor: null }),
  };
}

afterEach(() => {
  vi.restoreAllMocks();
});

it("shows corrections to a lead but not the audit log", async () => {
  const get = mockGet(routes("lead"));
  renderPage(<Page />);
  expect(await screen.findByText("#T-7")).toBeInTheDocument();
  expect(get).not.toHaveBeenCalledWith("/api/v1/corrections/audit", expect.anything());
  expect(screen.queryByText("users.role")).not.toBeInTheDocument();
});

it("shows the audit log to an admin", async () => {
  mockGet(routes("admin"));
  renderPage(<Page />);
  expect(await screen.findByText("users.role")).toBeInTheDocument();
});

it("does not query anything for a viewer", async () => {
  const get = mockGet(routes("viewer"));
  renderPage(<Page />);
  await screen.findByText(/lead/i);
  expect(get).toHaveBeenCalledTimes(1);
});
