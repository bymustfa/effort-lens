/**
 * A date input value (YYYY-MM-DD) as the start or end of that local day, in ISO.
 * API date ranges include both ends, so the end is the day's last millisecond.
 * Anything that is not a bare date (an ISO timestamp from a link) passes through.
 */
export function dayBound(value: string, end: boolean): string | undefined {
  if (!value) return undefined;
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) return value;
  return new Date(`${value}T${end ? "23:59:59.999" : "00:00:00"}`).toISOString();
}
