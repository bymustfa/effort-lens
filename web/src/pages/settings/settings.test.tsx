import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { api, type Schemas } from "@/api/client";

import { ModeConfirm } from "./ModeConfirm";
import Page from "./index";

const rules = {
  mode: "shadow",
  weights: {
    customer_messages_min: 3,
    customer_messages: 1.5,
    transfer_each: 0.75,
    transfer_max: 2,
    repeat_topic_30d: 1,
    reopen: 1,
    channel_switch: 0.5,
    wait_hours_min: 24,
    wait: 0.5,
    impact: { none: 0, degraded: 1, blocked: 2 },
    frustration_each: 0.5,
    repeating_info: 0.5,
  },
  escalation: {
    threshold: 5,
    cooldown_hours: 12,
    rescore_delta: 1,
    min_confidence: 0.6,
    routes: { billing: "#billing" },
    default_channel: "#support-leads",
    always_notify: [],
  },
} as Schemas["EditableSettings"];

const settings: Schemas["SettingsOut"] = {
  version: 4,
  updated_by: "U1",
  updated_at: "2026-11-02T09:00:00Z",
  editable_keys: ["escalation", "mode", "weights"],
  effective: rules,
  base: rules,
  override: {},
  readonly: {
    mask_pii: true,
    llm: { provider: "fake", model: "m", prompt_version: "v1", timeout_seconds: 30 },
    source: { type: "file", path: "x" },
    notifier: { type: "console" },
    ui: { base_url: "http://localhost:8000" },
  },
};

const simulation: Schemas["SimulationOut"] = {
  days: 30,
  since: "2026-10-01T00:00:00Z",
  summary: {
    evaluated: 5,
    tickets_changed: 1,
    score_changed: 0,
    newly_alerting: 0,
    no_longer_alerting: 1,
    channels_changed: 0,
    alerts_before: 1,
    alerts_after: 0,
  },
  skipped_unscored: 2,
  skipped_no_result: 0,
  truncated: false,
  changes_total: 1,
  changes: [
    {
      decision_id: 9,
      ticket_id: "T-9",
      created_at: "2026-11-01T10:00:00Z",
      before: { ces: 5.5, notify: true, channels: ["#billing"], reason: "threshold" },
      after: { ces: 5.5, notify: false, channels: [], reason: "below_threshold" },
    },
  ],
};

const history: Schemas["Page_HistoryEntry_"] = {
  items: [
    {
      id: 3,
      actor: "U1",
      action: "settings.mode",
      created_at: "2026-11-02T09:00:00Z",
      before: { mode: "dry-run" },
      after: { mode: "shadow" },
      changed: ["mode"],
    },
  ],
  next_cursor: null,
};

const preview: Schemas["LivePreview"] = {
  days: 7,
  since: "2026-11-01T00:00:00Z",
  shadow_decisions: 10,
  would_alert: 3,
  by_channel: { "#billing": 3 },
  skipped: 0,
};

function result<T>(data: T) {
  return { data, response: new Response(null, { status: 200 }) };
}

function renderWithClient(ui: React.ReactElement) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>{ui}</MemoryRouter>
    </QueryClientProvider>,
  );
}

let get: ReturnType<typeof vi.spyOn>;
let post: ReturnType<typeof vi.spyOn>;
let put: ReturnType<typeof vi.spyOn>;

beforeEach(() => {
  get = vi.spyOn(api, "GET").mockImplementation(((path: string) => {
    if (path === "/api/v1/settings") return Promise.resolve(result(settings));
    if (path === "/api/v1/settings/history") return Promise.resolve(result(history));
    if (path === "/api/v1/settings/live-preview") return Promise.resolve(result(preview));
    return Promise.reject(new Error(`unexpected GET ${path}`));
  }) as never);
  post = vi.spyOn(api, "POST").mockResolvedValue(result(simulation) as never);
  put = vi.spyOn(api, "PUT").mockResolvedValue(result(settings) as never);
});

afterEach(() => {
  vi.restoreAllMocks();
});

it("simulates the draft and shows the diff before saving", async () => {
  const user = userEvent.setup();
  renderWithClient(<Page />);
  const threshold = await screen.findByLabelText("Alert threshold");
  expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();

  await user.clear(threshold);
  await user.type(threshold, "7");
  await user.click(screen.getByRole("button", { name: "Simulate" }));

  expect(await screen.findByText("T-9")).toBeInTheDocument();
  expect(screen.getByText("#billing → no alert")).toBeInTheDocument();
  const [, args] = post.mock.calls[0] as [string, { body: Schemas["SimulateRequest"] }];
  expect(args.body.escalation?.threshold).toBe(7);
  expect(args.body.days).toBe(30);
  expect(put).not.toHaveBeenCalled();
});

it("saves with the version it loaded", async () => {
  const user = userEvent.setup();
  renderWithClient(<Page />);
  const cooldown = await screen.findByLabelText("Cooldown (hours)");
  await user.clear(cooldown);
  await user.type(cooldown, "6");
  await user.click(screen.getByRole("button", { name: "Save" }));

  await waitFor(() => expect(put).toHaveBeenCalled());
  const [path, args] = put.mock.calls[0] as [string, { body: Schemas["SettingsUpdate"] }];
  expect(path).toBe("/api/v1/settings");
  expect(args.body.version).toBe(4);
  expect(args.body.escalation?.cooldown_hours).toBe(6);
});

it("lists history with an undo and read-only settings", async () => {
  renderWithClient(<Page />);
  expect(await screen.findByText("Mode changed")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Undo" })).toBeInTheDocument();
  expect(screen.getByText("fake / m (v1)")).toBeInTheDocument();
});

it("keeps live mode off until 'live' is typed, and sends the confirmation", async () => {
  const user = userEvent.setup();
  const onClose = vi.fn();
  renderWithClient(<ModeConfirm open version={4} onClose={onClose} />);

  const preview = await screen.findByTestId("live-preview");
  expect(within(preview).getByText(/3 of 10 shadow decisions/)).toBeInTheDocument();
  expect(within(preview).getByText("#billing: 3")).toBeInTheDocument();

  const go = screen.getByRole("button", { name: "Go live" });
  expect(go).toBeDisabled();
  await user.type(screen.getByRole("textbox"), "live");
  expect(go).toBeEnabled();
  await user.click(go);

  await waitFor(() => expect(put).toHaveBeenCalled());
  const [path, args] = put.mock.calls[0] as [string, { body: Schemas["ModeUpdate"] }];
  expect(path).toBe("/api/v1/settings/mode");
  expect(args.body).toEqual({ version: 4, mode: "live", confirm: "live" });
  await waitFor(() => expect(onClose).toHaveBeenCalled());
});

it("asks for the live preview only while the dialog is open", () => {
  renderWithClient(<ModeConfirm open={false} version={1} onClose={() => undefined} />);
  expect(get).not.toHaveBeenCalled();
});
