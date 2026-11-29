import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";

import { ApiError, api } from "@/api/client";
import { renderPage, result } from "@/test/human";

import Page from "./index";

const outcome = {
  ticket_id: "T-9",
  score: 6.2,
  uncertain: false,
  threshold: 5,
  breakdown: { frustration: 2, repeat_contact: 1.5 },
  signals: {},
  labels: {
    category: "hardware",
    business_impact: "blocked",
    frustration: 3,
    confidence: 0.9,
    customer_repeating_info: false,
    reason: "POS is down",
  },
  would_escalate: true,
  channel: "#support-hardware",
  channels: ["#support-hardware"],
  escalation_reason: "threshold",
  model: "fake",
  prompt_version: "v1",
  cost_usd: 0.0123,
  input_tokens: 100,
  output_tokens: 20,
  latency_ms: 800,
  total_ms: 900,
  pii_masked: true,
};

afterEach(() => {
  vi.restoreAllMocks();
});

it("scores a ticket id and shows the breakdown, escalation and cost", async () => {
  const post = vi.spyOn(api, "POST").mockResolvedValue(result(outcome) as never);
  const user = userEvent.setup();
  renderPage(<Page />);
  await user.type(screen.getByLabelText("Ticket id", { selector: "input[type=text], input:not([type])" }), "T-9");
  await user.click(screen.getByRole("button", { name: "Score" }));
  expect(await screen.findByText("Would alert #support-hardware.")).toBeInTheDocument();
  expect(screen.getByText("frustration")).toBeInTheDocument();
  expect(screen.getByText(/\$0\.0123/)).toBeInTheDocument();
  expect(post.mock.calls[0]?.[0]).toBe("/api/v1/playground/score");
  expect((post.mock.calls[0] as unknown as [string, { body: unknown }])[1].body).toEqual({ ticket_id: "T-9" });
});

it("sends a pasted ticket and rejects text that is not JSON", async () => {
  const post = vi.spyOn(api, "POST").mockResolvedValue(result(outcome) as never);
  const user = userEvent.setup();
  renderPage(<Page />);
  await user.click(screen.getByLabelText("Paste a ticket"));
  const box = screen.getByLabelText("Ticket as JSON");
  await user.type(box, "not json");
  await user.click(screen.getByRole("button", { name: "Score" }));
  expect(await screen.findByText("The text is not a JSON ticket.")).toBeInTheDocument();
  expect(post).not.toHaveBeenCalled();

  await user.clear(box);
  await user.click(box);
  await user.paste('{"ticket_id":"T-1","subject":"s","created_at":"2026-11-01T10:00:00Z"}');
  await user.click(screen.getByRole("button", { name: "Score" }));
  await waitFor(() => expect(post).toHaveBeenCalled());
  expect((post.mock.calls[0] as unknown as [string, { body: { ticket: { ticket_id: string } } }])[1].body.ticket.ticket_id).toBe("T-1");
});

it("explains a rate limit", async () => {
  vi.spyOn(api, "POST").mockResolvedValue({
    error: { detail: "slow down" },
    response: new Response(null, { status: 429 }),
  } as never);
  const user = userEvent.setup();
  renderPage(<Page />);
  await user.type(screen.getByLabelText("Ticket id", { selector: "input[type=text], input:not([type])" }), "T-9");
  await user.click(screen.getByRole("button", { name: "Score" }));
  expect(await screen.findByText("Too many runs. Wait a moment and try again.")).toBeInTheDocument();
  expect(new ApiError(429, "x").status).toBe(429);
});
