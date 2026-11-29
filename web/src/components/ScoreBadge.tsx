import { formatNumber } from "@/lib/format";

/** A CES score, coloured against the escalation threshold. */
export function ScoreBadge({ score, threshold }: { score: number | null | undefined; threshold: number }) {
  if (score === null || score === undefined) {
    return <span className="badge bg-surface-2 text-muted">–</span>;
  }
  const tone =
    score >= threshold
      ? "bg-danger/15 text-danger"
      : score >= threshold - 1
        ? "bg-warning/15 text-warning"
        : "bg-success/15 text-success";
  return <span className={`badge tabular-nums ${tone}`}>{formatNumber(score)}</span>;
}
