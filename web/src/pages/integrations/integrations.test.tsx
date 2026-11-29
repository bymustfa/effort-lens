import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";

import { api } from "@/api/client";
import { mockGet, renderPage, result } from "@/test/human";

import Page from "./index";

const status = {
  zendesk: { configured: true, source_type: "zendesk", last_webhook_at: "2026-11-01T10:00:00Z" },
  slack: { configured: true, notifier_type: "slack", channels: ["#support-leads"] },
  llm: {
    provider: "anthropic",
    model: "claude-sonnet-5-5",
    window_hours: 24,
    last_success_at: "2026-11-01T10:00:00Z",
    calls: 10,
    errors: 1,
    error_rate: 0.1,
    avg_latency_ms: 1200,
    avg_cost_usd: 0.01,
    models: [],
  },
  worker: { last_processed_at: null, pending: 3, oldest_pending_at: null },
  database_ok: true,
  secrets: { slack_bot_token: true, anthropic_api_key: false },
};

afterEach(() => {
  vi.restoreAllMocks();
});

it("shows the cards and secrets as set or missing only", async () => {
  mockGet({ "/api/v1/integrations/status": result(status) });
  renderPage(<Page />);
  expect(await screen.findByText("#support-leads")).toBeInTheDocument();
  expect(screen.getByText("10 calls")).toBeInTheDocument();
  expect(screen.getByText("10%")).toBeInTheDocument();
  expect(screen.getByText("SLACK_BOT_TOKEN")).toBeInTheDocument();
  expect(screen.getByText("Set")).toBeInTheDocument();
  expect(screen.getByText("Missing")).toBeInTheDocument();
});

it("checks Slack now and lists unreachable channels", async () => {
  mockGet({ "/api/v1/integrations/status": result(status) });
  const post = vi.spyOn(api, "POST").mockResolvedValue(
    result({
      name: "slack",
      configured: true,
      ok: false,
      error: "Cannot reach 1 channel(s)",
      details: { channels: [{ channel: "#support-leads", ok: false, error: "not_in_channel" }] },
    }) as never,
  );
  const user = userEvent.setup();
  renderPage(<Page />);
  const buttons = await screen.findAllByRole("button", { name: "Check now" });
  await user.click(buttons[1]!);
  await waitFor(() => expect(post).toHaveBeenCalled());
  expect(post.mock.calls[0]?.[0]).toBe("/api/v1/integrations/{name}/test");
  expect(await screen.findByText("Cannot reach 1 channel(s)")).toBeInTheDocument();
  expect(screen.getByText("#support-leads: not_in_channel")).toBeInTheDocument();
});
