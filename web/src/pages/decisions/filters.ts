import { dayBound } from "@/lib/dates";

export const TEXT_FILTERS = ["ticket_id", "since", "until", "min_ces", "max_ces"] as const;
export const TEXT_LABELS = {
  ticket_id: "ticket",
  since: "since",
  until: "until",
  min_ces: "minCes",
  max_ces: "maxCes",
} as const;
const SELECT_FILTERS = ["category", "impact", "mode"] as const;
export const TRI_FILTERS = ["uncertain", "alerted", "corrected"] as const;

/** The filters the URL carries, as the API's query parameters. */
export function filtersFromParams(params: URLSearchParams): Record<string, string | number | boolean> {
  const query: Record<string, string | number | boolean> = {};
  for (const key of [...TEXT_FILTERS, ...SELECT_FILTERS]) {
    const value = params.get(key);
    if (!value) continue;
    if (key === "min_ces" || key === "max_ces") query[key] = Number(value);
    else if (key === "since" || key === "until") query[key] = dayBound(value, key === "until") ?? value;
    else query[key] = value;
  }
  for (const key of TRI_FILTERS) {
    const value = params.get(key);
    if (value === "true" || value === "false") query[key] = value === "true";
  }
  if (params.get("all") === "true") query.all = true;
  return query;
}
