import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

import { api, unwrap, type Schemas } from "@/api/client";
import { ErrorState, Loading } from "@/components/States";
import { formatNumber, formatPercent, formatUsd } from "@/lib/format";

function runLabel(run: { id: number; model: string | null; prompt_version: string | null }) {
  return `#${run.id} ${run.model ?? "?"} ${run.prompt_version ?? ""}`.trim();
}

export function Compare({ ids, onClose }: { ids: number[]; onClose: () => void }) {
  const { t } = useTranslation("eval");
  const query = useQuery({
    queryKey: ["eval", "compare", ids],
    queryFn: () => unwrap(api.GET("/api/v1/eval/compare", { params: { query: { ids } } })),
  });

  return (
    <section className="card mt-6 p-4" aria-label={t("compare.title")}>
      <div className="flex items-center justify-between">
        <h2 className="text-base font-semibold">{t("compare.title")}</h2>
        <button type="button" className="btn" onClick={onClose}>
          {t("compare.close")}
        </button>
      </div>
      {query.isPending ? <Loading /> : null}
      {query.isError ? <ErrorState error={query.error} onRetry={() => void query.refetch()} /> : null}
      {query.data ? <Body data={query.data} /> : null}
    </section>
  );
}

function Body({ data }: { data: Schemas["Comparison"] }) {
  const { t } = useTranslation("eval");
  const chart = [
    { metric: t("compare.precision"), ...Object.fromEntries(data.runs.map((r) => [`r${r.id}`, r.precision])) },
    { metric: t("compare.recall"), ...Object.fromEntries(data.runs.map((r) => [`r${r.id}`, r.recall])) },
    { metric: t("compare.f1"), ...Object.fromEntries(data.runs.map((r) => [`r${r.id}`, r.f1])) },
  ];
  const colors = ["var(--color-accent)", "var(--color-warning)", "var(--color-success)", "var(--color-danger)", "var(--color-muted)", "var(--color-border)"];
  const rows: { label: string; cell: (r: (typeof data.runs)[number]) => string }[] = [
    { label: t("compare.categoryAccuracy"), cell: (r) => formatPercent(r.category_accuracy) },
    { label: t("compare.spearman"), cell: (r) => formatNumber(r.spearman, 2) },
    { label: t("compare.scored"), cell: (r) => `${r.scored} / ${r.tickets}` },
    { label: t("compare.totalCost"), cell: (r) => formatUsd(r.total_cost_usd) },
    { label: t("compare.meanCost"), cell: (r) => formatUsd(r.mean_cost_usd) },
    {
      label: t("compare.latency"),
      cell: (r) => (r.mean_latency_ms === null ? "–" : t("compare.latencyMs", { value: formatNumber(r.mean_latency_ms, 0) })),
    },
  ];

  return (
    <>
      <h3 className="mt-3 text-sm font-medium">{t("compare.metrics")}</h3>
      <div className="mt-2 h-64" role="img" aria-label={t("compare.metrics")}>
        <ResponsiveContainer width="100%" height="100%">
          <BarChart data={chart}>
            <CartesianGrid strokeDasharray="3 3" stroke="var(--color-border)" />
            <XAxis dataKey="metric" tick={{ fontSize: 12 }} />
            <YAxis domain={[0, 1]} tick={{ fontSize: 12 }} />
            <Tooltip />
            <Legend />
            {data.runs.map((r, i) => (
              <Bar key={r.id} dataKey={`r${r.id}`} name={runLabel(r)} fill={colors[i % colors.length]} />
            ))}
          </BarChart>
        </ResponsiveContainer>
      </div>

      <div className="mt-4 overflow-x-auto">
        <table className="w-full text-left text-sm">
          <thead className="text-xs text-muted">
            <tr>
              <th className="py-1 pr-3" />
              {data.runs.map((r) => (
                <th key={r.id} className="py-1 pr-3 font-medium">
                  {runLabel(r)}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr key={row.label} className="border-t border-border">
                <th scope="row" className="py-1 pr-3 font-normal text-muted">
                  {row.label}
                </th>
                {data.runs.map((r) => (
                  <td key={r.id} className="py-1 pr-3 tabular-nums">
                    {row.cell(r)}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <h3 className="mt-4 text-sm font-medium">
        {data.disagreement_count === 0
          ? t("compare.noDisagreements")
          : t("compare.disagreements", { count: data.disagreement_count, shared: data.shared_tickets })}
      </h3>
      {data.disagreements.length > 0 ? (
        <div className="mt-2 overflow-x-auto">
          <table className="w-full text-left text-sm">
            <thead className="text-xs text-muted">
              <tr>
                <th className="py-1 pr-3">{t("compare.ticket")}</th>
                <th className="py-1 pr-3">{t("compare.gold")}</th>
                {data.runs.map((r) => (
                  <th key={r.id} className="py-1 pr-3 font-medium">
                    #{r.id}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {data.disagreements.map((d) => (
                <tr key={d.ticket_id} className="border-t border-border">
                  <td className="py-1 pr-3">{d.ticket_id}</td>
                  <td className="py-1 pr-3">{d.gold_effort}</td>
                  {data.runs.map((r) => {
                    const v = d.verdicts.find((x) => x.run_id === r.id);
                    return (
                      <td key={r.id} className={`py-1 pr-3 ${v?.correct ? "text-success" : "text-danger"}`}>
                        {v ? `${v.correct ? t("compare.right") : t("compare.wrong")} (${formatNumber(v.ces)})` : "–"}
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
    </>
  );
}
