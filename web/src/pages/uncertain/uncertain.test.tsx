import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { api } from "@/api/client";
import { me, mockGet, renderPage, result } from "@/test/human";

import Page from "./index";

const row = {
  id: 11,
  ticket_id: "T-11",
  created_at: "2026-11-01T10:00:00Z",
  ces: 4.2,
  confidence: 0.4,
  category: "billing",
  reason: "masked reason",
  uncertain: true,
};

let post: ReturnType<typeof vi.spyOn>;

beforeEach(() => {
  mockGet({
    "/api/v1/auth/me": me("lead"),
    "/api/v1/corrections/uncertain": result({ items: [row], next_cursor: null }),
    "/api/v1/corrections/uncertain/stats": result({ count: 1, avg_wait_hours: 3 }),
  });
  post = vi
    .spyOn(api, "POST")
    .mockResolvedValue(result({ correction: {}, notify_queued: false }) as never);
});

afterEach(() => {
  vi.restoreAllMocks();
});

it("lists the queue and resolves a ticket as normal", async () => {
  const user = userEvent.setup();
  renderPage(<Page />);
  expect(await screen.findByText("#T-11")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Normal" }));
  await waitFor(() => expect(post).toHaveBeenCalled());
  const [path, init] = post.mock.calls[0] as [string, { body: unknown }];
  expect(path).toBe("/api/v1/corrections/decisions/{decision_id}/resolve");
  expect(init.body).toMatchObject({ action: "normal" });
});

it("asks for confirmation before a high-effort alert", async () => {
  const user = userEvent.setup();
  renderPage(<Page />);
  await user.click(await screen.findByRole("button", { name: "High effort, send alert" }));
  expect(post).not.toHaveBeenCalled();
  await user.click(await screen.findByRole("button", { name: "Save and alert" }));
  await waitFor(() => expect(post).toHaveBeenCalled());
  expect((post.mock.calls[0] as [string, { body: unknown }])[1].body).toMatchObject({
    action: "high_alert",
  });
});

it("only sends a score inside 1 to 7", async () => {
  const user = userEvent.setup();
  renderPage(<Page />);
  const button = await screen.findByRole("button", { name: "Set score" });
  expect(button).toBeDisabled();
  await user.type(screen.getByLabelText("Score (1–7)"), "9");
  expect(button).toBeDisabled();
  await user.clear(screen.getByLabelText("Score (1–7)"));
  await user.type(screen.getByLabelText("Score (1–7)"), "6");
  expect(button).toBeEnabled();
});
