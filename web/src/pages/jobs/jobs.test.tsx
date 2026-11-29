import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";

import { api } from "@/api/client";
import { me, mockGet, renderPage, result } from "@/test/human";

import Page from "./index";

const job = (over: Record<string, unknown>) => ({
  id: 1,
  kind: "score",
  ticket_id: "T-1",
  status: "done",
  attempts: 1,
  max_attempts: 5,
  run_after: "2026-11-01T10:00:00Z",
  locked_at: null,
  last_error: null,
  created_at: "2026-11-01T10:00:00Z",
  updated_at: "2026-11-01T10:00:00Z",
  ...over,
});
const page = {
  items: [
    job({ id: 1, status: "failed", ticket_id: "T-1", last_error: "LLMUnavailable: timeout" }),
    job({ id: 2, status: "pending", ticket_id: "T-2" }),
  ],
  next_cursor: null,
  counts: { pending: 1, running: 0, done: 4, failed: 1, cancelled: 0 },
  oldest_pending_at: "2026-11-01T10:00:00Z",
};

function routes(role: string) {
  return { "/api/v1/auth/me": me(role), "/api/v1/jobs": result(page) };
}

afterEach(() => {
  vi.restoreAllMocks();
});

it("shows jobs, counts and the last error", async () => {
  mockGet(routes("viewer"));
  renderPage(<Page />);
  expect(await screen.findByText("LLMUnavailable: timeout")).toBeInTheDocument();
  expect(screen.getByText("T-2")).toBeInTheDocument();
  expect(screen.getByText("4")).toBeInTheDocument();
});

it("gives a viewer no action buttons", async () => {
  mockGet(routes("viewer"));
  renderPage(<Page />);
  await screen.findByText("LLMUnavailable: timeout");
  expect(screen.queryByRole("button", { name: "Retry" })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Retry all failed" })).not.toBeInTheDocument();
});

it("retries a failed job for an admin", async () => {
  mockGet(routes("admin"));
  const post = vi.spyOn(api, "POST").mockResolvedValue(result({ id: 1 }) as never);
  const user = userEvent.setup();
  renderPage(<Page />);
  await user.click(await screen.findByRole("button", { name: "Retry" }));
  await waitFor(() => expect(post).toHaveBeenCalled());
  expect(post.mock.calls[0]?.[0]).toBe("/api/v1/jobs/{job_id}/retry");
});

it("asks before cancelling a pending job", async () => {
  mockGet(routes("admin"));
  const post = vi.spyOn(api, "POST").mockResolvedValue(result({ id: 2 }) as never);
  const user = userEvent.setup();
  renderPage(<Page />);
  await user.click(await screen.findByRole("button", { name: "Cancel" }));
  expect(post).not.toHaveBeenCalled();
  const dialog = await screen.findByRole("dialog");
  await user.click(within(dialog).getAllByRole("button", { name: "Cancel" }).at(-1)!);
  await waitFor(() => expect(post).toHaveBeenCalled());
  expect(post.mock.calls[0]?.[0]).toBe("/api/v1/jobs/{job_id}/cancel");
});

it("filters by status", async () => {
  const get = mockGet(routes("viewer"));
  const user = userEvent.setup();
  renderPage(<Page />);
  await screen.findByText("T-2");
  await user.selectOptions(screen.getByLabelText("Status"), "failed");
  await waitFor(() =>
    expect(get).toHaveBeenCalledWith(
      "/api/v1/jobs",
      expect.objectContaining({
        params: { query: expect.objectContaining({ status: "failed" }) },
      }),
    ),
  );
});
