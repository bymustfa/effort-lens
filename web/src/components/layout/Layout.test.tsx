import { render, screen } from "@testing-library/react";
import { expect, it } from "vitest";

import { navFor } from "@/components/layout/Layout";
import { ModeBadge } from "@/components/layout/ModeBadge";
import { safeNext } from "@/lib/safeNext";

it("shows each role only the pages it can use", () => {
  const keys = (role?: string) => navFor(role).map((page) => page.key);
  expect(keys(undefined)).toEqual([]);
  expect(keys("viewer")).toEqual(["overview", "decisions", "corrections", "notifications"]);
  expect(keys("lead")).toContain("uncertain");
  expect(keys("lead")).not.toContain("settings");
  expect(keys("developer")).toHaveLength(12);
});

it("labels the mode", () => {
  render(<ModeBadge mode="live" />);
  expect(screen.getByTestId("mode-badge")).toHaveTextContent("Live");
});

it.each([
  ["/decisions/7", "/decisions/7"],
  ["//evil.example", "/"],
  ["/\\evil.example", "/"],
  ["https://evil.example", "/"],
  [null, "/"],
])("keeps next=%s on this site", (input, expected) => {
  expect(safeNext(input)).toBe(expected);
});
