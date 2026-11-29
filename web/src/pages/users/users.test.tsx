import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { api } from "@/api/client";
import { me, mockGet, renderPage, result } from "@/test/human";

import Page from "./index";

const users = [
  { id: 1, name: "Ada", slack_user_id: "U1", role: "admin", created_at: "2026-10-01T00:00:00Z", last_login_at: null },
  { id: 2, name: "Bob", slack_user_id: "U2", role: "viewer", created_at: "2026-10-01T00:00:00Z", last_login_at: null },
];

let patch: ReturnType<typeof vi.spyOn>;

beforeEach(() => {
  mockGet({ "/api/v1/auth/me": me("admin", 1), "/api/v1/users": result(users) });
  patch = vi.spyOn(api, "PATCH").mockResolvedValue(result(users[1]) as never);
});

afterEach(() => {
  vi.restoreAllMocks();
});

it("lets an admin change another user's role but not their own", async () => {
  const user = userEvent.setup();
  renderPage(<Page />);
  const own = await screen.findByLabelText("Role for Ada");
  expect(own).toBeDisabled();
  await user.selectOptions(screen.getByLabelText("Role for Bob"), "lead");
  await waitFor(() => expect(patch).toHaveBeenCalled());
  const [path, init] = patch.mock.calls[0] as [string, { body: unknown; params: unknown }];
  expect(path).toBe("/api/v1/users/{user_id}");
  expect(init.body).toEqual({ role: "lead" });
  expect(await screen.findByText("Role updated.")).toBeInTheDocument();
});

it("disables roles above the signed-in user's own", async () => {
  mockGet({ "/api/v1/auth/me": me("lead", 3), "/api/v1/users": result(users) });
  renderPage(<Page />);
  const select = await screen.findByLabelText("Role for Bob");
  expect(within(select).getByRole("option", { name: /admin/i })).toBeDisabled();
});
