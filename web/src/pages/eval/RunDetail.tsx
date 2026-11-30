import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";

import { api, unwrap, type Schemas } from "@/api/client";
import { ErrorState, Loading } from "@/components/States";
import { formatNumber, formatPercent, formatUsd } from "@/lib/format";

function targetValue(value: number | null, percent: boolean) {
  return percent ? formatPercent(value, 1) : formatNumber(value, 2);
}

export function RunDetail({ id, onClose }: { id: number; onClose: () => void }) {
  const { t } = useTranslation("eval");
  const query = useQuery({
    queryKey: ["eval", "run", id],
    queryFn: () => unwrap(api.GET("/api/v1/eval/runs/{run_id}", { params: { path: { run_id: id } } })),
  });

  return (
    <section className="card mt-6 p-4" aria-label={t("detail.title", { id })}>
      <div className="flex items-center justify-between">
        <h2 className="text-base font-semibold">{t("detail.title", { id })}</h2>
        <button type="button" className="btn" onClick={onClose}>
          {t("detail.close")}
        </button>
      </div>
      {query.isPending ? <Loading /> : null}
      {query.isError ? <ErrorState error={query.error} onRetry={() => void query.refetch()} /> : null}
      {query.data ? <Body run={query.data} /> : null}
    </section>
  );
}

function Body({ run }: { run: Schemas["EvalRunDetail"] }) {
  const { t } = useTranslation("eval");
  const report = run.report;
  if (run.status === "failed") {
    return <p role="alert" className="mt-3 text-sm text-danger">{run.error ? t("detail.failed", { error: run.error }) : t("detail.failedNoDetail")}</p>;
  }
  if (!report) return <p className="mt-3 text-sm text-muted">{t("detail.noReport")}</p>;

  const categories = Object.keys(report.confusion_matrix);
  const columns = [...new Set(categories.flatMap((c) => Object.keys(report.confusion_matrix[c] ?? {})))];

  return (
    <div className="mt-3 space-y-6 text-sm">
      <dl className="grid gap-3 sm:grid-cols-4">
        <div>
          <dt className="text-xs text-muted">{t("detail.summary")}</dt>
          <dd>{t("detail.scoredOf", { scored: report.scored, tickets: report.tickets })}</dd>
          <dd className="text-xs text-muted">{t("detail.runsEach", { count: report.runs })}</dd>
        </div>
        <div>
          <dt className="text-xs text-muted">{t("detail.cost")}</dt>
          <dd className="tabular-nums">{formatUsd(report.total_cost_usd)}</dd>
        </div>
        <div>
          <dt className="text-xs text-muted">{t("detail.latency")}</dt>
          <dd className="tabular-nums">{t("compare.latencyMs", { value: formatNumber(report.mean_latency_ms, 0) })}</dd>
        </div>
        <div>
          <dt className="text-xs text-muted">{t("cols.f1")}</dt>
          <dd className="tabular-nums">{formatPercent(report.high.f1, 1)}</dd>
          <dd className="text-xs text-muted">{t("detail.threshold", { value: formatNumber(report.threshold) })}</dd>
        </div>
      </dl>

      <div>
        <h3 className="font-medium">{t("detail.targets")}</h3>
        <table className="mt-2 w-full text-left">
          <thead className="text-xs text-muted">
            <tr>
              <th className="py-1 pr-3" />
              <th className="py-1 pr-3">{t("detail.measured")}</th>
              <th className="py-1 pr-3">{t("detail.target")}</th>
              <th className="py-1">{t("detail.result")}</th>
            </tr>
          </thead>
          <tbody>
            {run.targets.map((target) => (
              <tr key={target.name} className="border-t border-border">
                <th scope="row" className="py-1 pr-3 font-normal">{target.name}</th>
                <td className="py-1 pr-3 tabular-nums">{targetValue(target.measured, target.percent)}</td>
                <td className="py-1 pr-3 tabular-nums">
                  {target.at_least ? "≥" : "≤"} {targetValue(target.limit, target.percent)}
                </td>
                <td
                  className={`py-1 ${target.passed === null ? "text-muted" : target.passed ? "text-success" : "text-danger"}`}
                >
                  {target.passed === null ? t("detail.unknown") : target.passed ? t("detail.passed") : t("detail.missed")}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <div>
        <h3 className="font-medium">{t("detail.thresholds")}</h3>
        <table className="mt-2 w-full text-left">
          <thead className="text-xs text-muted">
            <tr>
              <th className="py-1 pr-3">{t("detail.thresholdCol")}</th>
              <th className="py-1 pr-3">{t("cols.precision")}</th>
              <th className="py-1 pr-3">{t("cols.recall")}</th>
              <th className="py-1">{t("cols.f1")}</th>
            </tr>
          </thead>
          <tbody>
            {report.threshold_sweep.map((point) => (
              <tr key={point.threshold} className="border-t border-border">
                <td className="py-1 pr-3 tabular-nums">{formatNumber(point.threshold)}</td>
                <td className="py-1 pr-3 tabular-nums">{formatPercent(point.precision)}</td>
                <td className="py-1 pr-3 tabular-nums">{formatPercent(point.recall)}</td>
                <td className="py-1 tabular-nums">{formatPercent(point.f1)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {categories.length > 0 ? (
        <div className="overflow-x-auto">
          <h3 className="font-medium">{t("detail.confusion")}</h3>
          <p className="text-xs text-muted">{t("detail.confusionHelp")}</p>
          <table className="mt-2 text-left">
            <thead className="text-xs text-muted">
              <tr>
                <th className="py-1 pr-3" />
                {columns.map((c) => (
                  <th key={c} className="py-1 pr-3 font-medium">{c}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {categories.map((row) => (
                <tr key={row} className="border-t border-border">
                  <th scope="row" className="py-1 pr-3 font-medium">{row}</th>
                  {columns.map((c) => (
                    <td key={c} className="py-1 pr-3 tabular-nums">{report.confusion_matrix[row]?.[c] ?? 0}</td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}

      {report.worst_errors.length > 0 ? (
        <div className="overflow-x-auto">
          <h3 className="font-medium">{t("detail.worst")}</h3>
          <table className="mt-2 w-full text-left">
            <thead className="text-xs text-muted">
              <tr>
                <th className="py-1 pr-3">{t("detail.worstCols.ticket")}</th>
                <th className="py-1 pr-3">{t("detail.worstCols.gold")}</th>
                <th className="py-1 pr-3">{t("detail.worstCols.ces")}</th>
                <th className="py-1 pr-3">{t("detail.worstCols.error")}</th>
                <th className="py-1">{t("detail.worstCols.reason")}</th>
              </tr>
            </thead>
            <tbody>
              {report.worst_errors.map((e) => (
                <tr key={e.ticket_id} className="border-t border-border align-top">
                  <td className="py-1 pr-3">{e.ticket_id}</td>
                  <td className="py-1 pr-3 tabular-nums">{formatNumber(e.gold_ces)}</td>
                  <td className="py-1 pr-3 tabular-nums">{formatNumber(e.ces)}</td>
                  <td className="py-1 pr-3 tabular-nums">
                    {formatNumber(e.abs_error)}
                    {e.missed_high ? <span className="badge ml-2">{t("detail.missedHigh")}</span> : null}
                  </td>
                  <td className="py-1 text-muted">{e.reason ?? "–"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
    </div>
  );
}
