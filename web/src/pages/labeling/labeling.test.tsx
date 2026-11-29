import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";

import { api, type Schemas } from "@/api/client";
import { mockGet, renderPage, result } from "@/test/human";

import Page from "./index";

const progress: Schemas["Progress"] = {
  labeled_by_me: 3,
  labeled_tickets: 40,
  target: 200,
  agreement: { shared_tickets: 5, labeler_agreement: 0.8, compared_with_model: 20, model_agreement: 0.65 },
};

const next: Schemas["NextTicket"] = {
  decision_id: 9,
  remaining: 12,
  ticket: {
    ticket_id: "1001",
    subject: "Terminal down",
    status: "open",
    created_at: "2026-11-02T09:00:00Z",
    comments: [
      {
        id: "c1",
        author_role: "customer",
        body: "Call me on [PHONE]",
        created_at: "2026-11-02T09:00:00Z",
        public: true,
        channel: "email",
      },
    ],
  },
};

afterEach(() => vi.restoreAllMocks());

function routes(nextData: Schemas["NextTicket"] = next) {
  return mockGet({
    "/api/v1/labeling/progress": result(progress),
    "/api/v1/labeling/next": result(nextData),
  });
}

it("shows the masked ticket, progress and the shortcut hint", async () => {
  routes();
  renderPage(<Page />);
  expect(await screen.findByText("Terminal down")).toBeInTheDocument();
  expect(screen.getByText("Call me on [PHONE]")).toBeInTheDocument();
  expect(screen.getByRole("progressbar")).toHaveAttribute("aria-valuenow", "40");
  expect(screen.getByText("80%")).toBeInTheDocument();
  expect(screen.getByLabelText("Keyboard")).toBeInTheDocument();
});

it("saves the label picked with the keyboard", async () => {
  routes();
  const post = vi.spyOn(api, "POST").mockResolvedValue(result({ id: 1 }) as never);
  renderPage(<Page />);
  await screen.findByText("Terminal down");
  const user = userEvent.setup();
  await user.keyboard("3");
  await waitFor(() => expect(screen.getByRole("radio", { name: /High/ })).toBeChecked());
  await user.keyboard("{Enter}");
  await waitFor(() => expect(post).toHaveBeenCalled());
  expect(post.mock.calls[0]?.[1]).toMatchObject({
    body: { ticket_id: "1001", effort: "high", decision_id: 9 },
  });
});

it("asks for an effort before saving", async () => {
  routes();
  const post = vi.spyOn(api, "POST");
  renderPage(<Page />);
  await screen.findByText("Terminal down");
  await userEvent.click(screen.getByRole("button", { name: "Save and next" }));
  expect(await screen.findByRole("alert")).toBeInTheDocument();
  expect(post).not.toHaveBeenCalled();
});

it("skips by excluding the ticket from the next request", async () => {
  const get = routes();
  renderPage(<Page />);
  await screen.findByText("Terminal down");
  await userEvent.keyboard("s");
  await waitFor(() =>
    expect(get).toHaveBeenCalledWith(
      "/api/v1/labeling/next",
      expect.objectContaining({ params: { query: { sample: "auto", exclude: ["1001"] } } }),
    ),
  );
});

it("says so when nothing is left", async () => {
  routes({ ticket: null, decision_id: null, remaining: 0 });
  renderPage(<Page />);
  expect(await screen.findByText(/no more tickets|nothing left|all caught up/i)).toBeInTheDocument();
});
