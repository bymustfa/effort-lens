import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it } from "vitest";

import type { Schemas } from "@/api/client";

import { ThresholdSlider } from "./ThresholdSlider";

const distribution: Schemas["ScoreDistribution"] = {
  days: 10,
  threshold: 5,
  ces: [2, 4.5, 5, 5.5, 6, 7],
  corrections: [{ ces: 5.2, new_score: 3 }],
};

it("counts tickets at the current threshold first", () => {
  render(<ThresholdSlider distribution={distribution} />);
  expect(screen.getByText("4 tickets would alert")).toBeInTheDocument();
  expect(screen.getByText("About 0.4 per day over the last 10 days")).toBeInTheDocument();
});

it("recounts, shows the change and the avoided corrected alerts when raised", () => {
  render(<ThresholdSlider distribution={distribution} />);
  fireEvent.change(screen.getByRole("slider"), { target: { value: "6" } });
  expect(screen.getByText("2 tickets would alert")).toBeInTheDocument();
  expect(screen.getByText("-2 compared with the current threshold")).toBeInTheDocument();
  expect(screen.getByText(/1 alert that people corrected/)).toBeInTheDocument();
});
