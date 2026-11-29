import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";

import { api } from "@/api/client";
import { me, mockGet, renderPage, result } from "@/test/human";

import { DecisionActions } from "./DecisionActions";

const decision = { id: 5, ticket_id: "T-5", uncertain: false };

afterEach(() => {
  vi.restoreAllMocks();
});

it("renders nothing for a viewer", async () => {
  const get = mockGet({ "/api/v1/auth/me": me("viewer") });
  const { container } = renderPage(<DecisionActions decision={decision} />);
  await waitFor(() => expect(get).toHaveBeenCalled());
  expect(container).toBeEmptyDOMElement();
});

it("confirms before saving a corrected score", async () => {
  mockGet({ "/api/v1/auth/me": me("lead") });
  const post = vi.spyOn(api, "POST").mockResolvedValue(result({}) as never);
  const user = userEvent.setup();
  renderPage(<DecisionActions decision={decision} />);
  await user.type(await screen.findByLabelText("New score (1–7)"), "6");
  await user.click(screen.getByRole("button", { name: "Save correction" }));
  expect(post).not.toHaveBeenCalled();
  const buttons = await screen.findAllByRole("button", { name: "Save correction" });
  await user.click(buttons[buttons.length - 1]!);
  await waitFor(() => expect(post).toHaveBeenCalled());
  expect((post.mock.calls[0] as unknown as [string, { body: unknown }])[1].body).toMatchObject({
    score: 6,
    confirm: false,
  });
});

it("queues a rescore", async () => {
  mockGet({ "/api/v1/auth/me": me("lead") });
  const post = vi.spyOn(api, "POST").mockResolvedValue(result({ queued: true }) as never);
  const user = userEvent.setup();
  renderPage(<DecisionActions decision={decision} />);
  await user.click(await screen.findByRole("button", { name: "Rescore" }));
  await waitFor(() => expect(post).toHaveBeenCalled());
  expect(post.mock.calls[0]?.[0]).toBe("/api/v1/corrections/tickets/{ticket_id}/rescore");
});
