import { useQuery } from "@tanstack/react-query";
import { useMemo } from "react";
import { useTranslation } from "react-i18next";
import { Link, useNavigate, useSearchParams } from "react-router";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  ComposedChart,
  Line,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

import { api, unwrap, type Schemas } from "@/api/client";
import { PageHeader } from "@/components/PageHeader";
import { ScoreBadge } from "@/components/ScoreBadge";
import { Empty, ErrorState, Loading } from "@/components/States";
import { ThresholdSlider } from "@/components/ThresholdSlider";
import { BIN, SCORE_MIN, histogram } from "./histogram";
import { LIVE_REFETCH_MS } from "@/queryClient";
import { formatDay, formatNumber, formatPercent, formatRelative, formatUsd } from "@/lib/format";

const WINDOWS = [7, 14, 30, 90] as const;
function Stat({
  label,
  value,
  hint,
  compact = false,
}: {
  label: string;
  value: string;
  hint?: string;
  compact?: boolean;
}) {
  return (
    <div className={compact ? "card p-4" : "card p-5"}>
      <dt className="text-xs uppercase text-muted">{label}</dt>
      <dd className={`mt-1 font-medium tabular-nums ${compact ? "text-xl" : "text-3xl"}`}>{value}</dd>
      {hint ? <p className="mt-1 text-xs text-muted">{hint}</p> : null}
    </div>
  );
}

function Matrix({ rows }: { rows: Schemas["CategoryImpactCount"][] }) {
  const { t } = useTranslation("overview");
  const categories = ["billing", "hardware", "onboarding", "software", "other"] as const;
  const impacts = ["none", "degraded", "blocked"] as const;
  const count = (category: string, impact: string) =>
    rows.find((row) => row.category === category && row.business_impact === impact)?.count ?? 0;
  return (
    <section className="card overflow-x-auto p-4">
      <h2 className="text-base font-medium">{t("matrix.title")}</h2>
      <table className="mt-3 w-full text-sm">
        <thead className="text-xs uppercase text-muted">
          <tr>
            <th className="py-1 pr-3 text-left font-medium">{t("matrix.category")}</th>
            {impacts.map((impact) => (
              <th key={impact} className="py-1 text-right font-medium">
                {t(`impact.${impact}`)}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {categories.map((category) => (
            <tr key={category} className="border-t border-border">
              <th scope="row" className="py-2 pr-3 text-left font-normal">
                {t(`category.${category}`)}
              </th>
              {impacts.map((impact) => (
                <td key={impact} className="py-2 text-right tabular-nums">
                  {count(category, impact)}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}

const AXIS = { fontSize: 12, fill: "var(--color-muted)", fontFamily: "var(--font-mono)" };

export default function Page() {
  const { t } = useTranslation("overview");
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const requested = Number(params.get("days"));
  const days = (WINDOWS as readonly number[]).includes(requested) ? requested : 7;

  const overview = useQuery({
    queryKey: ["stats", "overview", days],
    queryFn: () => unwrap(api.GET("/api/v1/stats/overview", { params: { query: { days } } })),
    refetchInterval: LIVE_REFETCH_MS,
  });
  const distribution = useQuery({
    queryKey: ["stats", "distribution", days],
    queryFn: () =>
      unwrap(api.GET("/api/v1/stats/score-distribution", { params: { query: { days } } })),
    refetchInterval: LIVE_REFETCH_MS,
  });

  const bins = useMemo(() => histogram(distribution.data?.ces ?? []), [distribution.data]);

  const header = (
    <PageHeader
      title={t("title")}
      subtitle={t("subtitle")}
      actions={
        <label className="text-sm">
          <span className="sr-only">{t("window.label")}</span>
          <select
            className="input"
            value={days}
            onChange={(event) => setParams({ days: event.target.value })}
          >
            {WINDOWS.map((value) => (
              <option key={value} value={value}>
                {t("window.days", { count: value })}
              </option>
            ))}
          </select>
        </label>
      }
    />
  );

  if (overview.isPending) return <>{header}<Loading /></>;
  if (overview.isError) {
    return <>{header}<ErrorState error={overview.error} onRetry={() => void overview.refetch()} /></>;
  }
  const data = overview.data;

  return (
    <>
      {header}
      <dl className="grid gap-3 sm:grid-cols-3">
        <Stat label={t("stats.scored")} value={String(data.scored)} hint={`${t("stats.unscored")}: ${data.unscored}`} />
        <Stat
          label={t("stats.highEffort")}
          value={String(data.high_effort)}
          hint={t("stats.highEffortHint", { threshold: formatNumber(data.threshold) })}
        />
        <Stat label={t("stats.uncertain")} value={String(data.uncertain)} />
      </dl>
      <dl className="mt-3 grid gap-3 sm:grid-cols-3 lg:grid-cols-5">
        <Stat compact label={t("stats.alerts")} value={String(data.alerts_sent)} />
        <Stat compact label={t("stats.cost")} value={formatUsd(data.cost_usd)} />
        <Stat
          compact
          label={t("stats.latency")}
          value={
            data.avg_latency_ms === null || data.avg_latency_ms === undefined
              ? "–"
              : t("stats.latencyValue", { ms: Math.round(data.avg_latency_ms) })
          }
        />
        <Stat
          compact
          label={t("stats.correctedShare")}
          value={data.alerts_sent === 0 ? t("stats.noAlerts") : formatPercent(data.corrected_alert_share)}
        />
        <Stat
          compact
          label={t("stats.correctionDelta")}
          value={formatNumber(data.avg_correction_delta)}
          hint={t("stats.correctionDeltaHint")}
        />
      </dl>

      <section className="card mt-6 p-5">
        <h2 className="text-base font-medium">{t("trend.title")}</h2>
        <div className="mt-3 h-64" role="img" aria-label={t("trend.title")}>
          <ResponsiveContainer width="100%" height="100%">
            <ComposedChart data={data.trend}>
              <CartesianGrid vertical={false} stroke="var(--color-border)" />
              <XAxis dataKey="day" tick={AXIS} axisLine={false} tickLine={false} tickFormatter={formatDay} minTickGap={24} />
              <YAxis allowDecimals={false} tick={AXIS} axisLine={false} tickLine={false} />
              <Tooltip labelFormatter={(label) => formatDay(String(label))} />
              <Bar dataKey="scored" name={t("trend.scored")} fill="var(--color-border)" radius={[4, 4, 0, 0]} isAnimationActive={false} />
              <Line
                dataKey="high_effort"
                name={t("trend.highEffort")}
                stroke="var(--color-accent)"
                strokeWidth={2}
                type="monotone"
                dot={false}
                isAnimationActive={false}
              />
            </ComposedChart>
          </ResponsiveContainer>
        </div>
      </section>

      <div className="mt-6 grid gap-6 lg:grid-cols-2">
        <section className="card p-5">
          <h2 className="text-base font-medium">{t("distribution.title")}</h2>
          {distribution.isError ? (
            <ErrorState error={distribution.error} />
          ) : !distribution.data || distribution.data.ces.length === 0 ? (
            <Empty>{t("distribution.empty")}</Empty>
          ) : (
            <div className="mt-3 h-56" role="img" aria-label={t("distribution.title")}>
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={bins}>
                  <CartesianGrid vertical={false} stroke="var(--color-border)" />
                  <XAxis dataKey="from" tick={AXIS} axisLine={false} tickLine={false} />
                  <YAxis allowDecimals={false} tick={AXIS} axisLine={false} tickLine={false} />
                  <Tooltip />
                  <Bar dataKey="count" name={t("distribution.tickets")} isAnimationActive={false}>
                    {bins.map((bin) => (
                      <Cell
                        key={bin.from}
                        fill={bin.from + BIN > distribution.data.threshold ? "var(--color-accent)" : "var(--color-border)"}
                      />
                    ))}
                  </Bar>
                  <ReferenceLine
                    x={Math.floor((distribution.data.threshold - SCORE_MIN) / BIN) * BIN + SCORE_MIN}
                    stroke="var(--color-muted)"
                    label={{ value: t("distribution.threshold", { threshold: formatNumber(distribution.data.threshold) }), fontSize: 11 }}
                  />
                </BarChart>
              </ResponsiveContainer>
            </div>
          )}
        </section>
        {distribution.data ? <ThresholdSlider distribution={distribution.data} /> : null}
      </div>

      <div className="mt-6 grid gap-6 lg:grid-cols-2">
        <Matrix rows={data.category_by_impact} />
        <section className="card p-5">
          <h2 className="text-base font-medium">{t("top.title")}</h2>
          <p className="text-sm text-muted">{t("top.subtitle")}</p>
          {data.top_open.length === 0 ? (
            <Empty>{t("top.empty")}</Empty>
          ) : (
            <table className="mt-3 w-full text-sm">
              <thead className="text-xs uppercase text-muted">
                <tr>
                  <th className="py-1 pr-3 text-left font-medium">{t("top.ticket")}</th>
                  <th className="py-1 pr-3 text-left font-medium">{t("top.score")}</th>
                  <th className="py-1 pr-3 text-left font-medium">{t("top.category")}</th>
                  <th className="py-1 text-right font-medium">{t("top.when")}</th>
                </tr>
              </thead>
              <tbody>
                {data.top_open.map((row) => (
                  <tr
                    key={row.id}
                    className="hover-row cursor-pointer border-t border-border"
                    onClick={() => void navigate(`/decisions/${row.id}`)}
                  >
                    <td className="py-2 pr-3">
                      <Link
                        to={`/decisions/${row.id}`}
                        className="text-accent hover:underline"
                        onClick={(event) => event.stopPropagation()}
                      >
                        {row.ticket_id}
                      </Link>
                    </td>
                    <td className="py-2 pr-3">
                      <ScoreBadge score={row.ces} threshold={data.threshold} />
                    </td>
                    <td className="py-2 pr-3">{row.category ? t(`category.${row.category}`) : "–"}</td>
                    <td className="py-2 text-right text-muted">{formatRelative(row.created_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </section>
      </div>
    </>
  );
}
