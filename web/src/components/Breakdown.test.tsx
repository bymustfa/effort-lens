import { render, screen } from "@testing-library/react";
import { expect, it } from "vitest";

import { Breakdown } from "./Breakdown";

const items = [
  { key: "customer_messages", label: "Customer messages", points: 1.5 },
  { key: "transfers", label: "Transfers", points: 0 },
];

it("lists each part and dims the ones that added nothing", () => {
  render(<Breakdown items={items} uncapped={1.5} ces={1.5} />);
  const rows = screen.getAllByTestId("breakdown-row");
  expect(rows).toHaveLength(2);
  expect(rows[0]).toHaveTextContent("+1.5");
  expect(rows[1]).toHaveClass("text-muted");
  expect(screen.queryByText("Capped at 7")).not.toBeInTheDocument();
});

it("shows the uncapped total when the score was capped", () => {
  render(<Breakdown items={items} uncapped={8.5} ces={7} />);
  expect(screen.getByText("Capped at 7")).toBeInTheDocument();
  expect(screen.getByText("8.5")).toBeInTheDocument();
  expect(screen.getByText("7.0")).toBeInTheDocument();
});
