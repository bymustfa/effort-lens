import { useInfiniteQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { api, unwrap, type Schemas } from "@/api/client";
import { useMe } from "@/auth";
import { PageHeader } from "@/components/PageHeader";
import { Empty, ErrorState, Loading } from "@/components/States";
import { formatDateTime, formatNumber, formatPercent, formatUsd } from "@/lib/format";
import { hasRole } from "@/lib/roles";
import { LIVE_REFETCH_MS } from "@/queryClient";

import { Compare } from "./Compare";
import { NewRun } from "./NewRun";
import { RunDetail } from "./RunDetail";

const MAX_COMPARE = 6;
const STATUSES = ["pending", "running", "done", "failed"] as const;

function statusLabel(status: string, t: (key: string) => string) {
  return (STATUSES as readonly string[]).includes(status) ? t(`status.${status}`) : status;
}

export default function Page() {
  const { t } = useTranslation("eval");
  const me = useMe();
  const isAdmin = hasRole(me.data?.user.role, "admin");
  const [selected, setSelected] = useState<number[]>([]);
  const [comparing, setComparing] = useState(false);
  const [detail, setDetail] = useState<number | null>(null);
  const [creating, setCreating] = useState(false);

  const runs = useInfiniteQuery({
    queryKey: ["eval", "runs"],
    queryFn: ({ pageParam }) =>
      unwrap(api.GET("/api/v1/eval/runs", { params: { query: { cursor: pageParam, limit: 20 } } })),
    initialPageParam: null as string | null,
    getNextPageParam: (page) => page.next_cursor ?? null,
    refetchInterval: LIVE_REFETCH_MS,
  });
  const items: Schemas["EvalRunSummary"][] = runs.data?.pages.flatMap((p) => p.items) ?? [];

  function toggle(id: number) {
    setComparing(false);
    setSelected((ids) => (ids.includes(id) ? ids.filter((x) => x !== id) : [...ids, id]));
  }

  return (
    <>
      <PageHeader
        title={t("title")}
        subtitle={t("subtitle")}
        actions={
          <>
            <button
              type="button"
              className="btn"
              disabled={selected.length < 2}
              onClick={() => setComparing(true)}
            >
              {t("compare.action", { count: selected.length })}
            </button>
            {isAdmin ? (
              <button type="button" className="btn btn-primary" onClick={() => setCreating((v) => !v)}>
                {t("newRun")}
              </button>
            ) : null}
          </>
        }
      />

      {creating && isAdmin ? <NewRun /> : null}

      <section className="card mt-6 overflow-x-auto p-4" aria-label={t("runs.title")}>
        <h2 className="text-base font-semibold">{t("runs.title")}</h2>
        <p className="text-xs text-muted">{t("compare.hint")}</p>
        {runs.isPending ? <Loading /> : null}
        {runs.isError ? <ErrorState error={runs.error} onRetry={() => void runs.refetch()} /> : null}
        {runs.data && items.length === 0 ? <Empty>{t("runs.empty")}</Empty> : null}
        {items.length > 0 ? (
          <table className="mt-2 w-full text-left text-sm">
            <thead className="text-xs text-muted">
              <tr>
                <th className="py-1 pr-2" />
                <th className="py-1 pr-3">{t("cols.id")}</th>
                <th className="py-1 pr-3">{t("cols.status")}</th>
                <th className="py-1 pr-3">{t("cols.dataset")}</th>
                <th className="py-1 pr-3">{t("cols.model")}</th>
                <th className="py-1 pr-3">{t("cols.prompt")}</th>
                <th className="py-1 pr-3">{t("cols.tickets")}</th>
                <th className="py-1 pr-3">{t("cols.precision")}</th>
                <th className="py-1 pr-3">{t("cols.recall")}</th>
                <th className="py-1 pr-3">{t("cols.f1")}</th>
                <th className="py-1 pr-3">{t("cols.cost")}</th>
                <th className="py-1 pr-3">{t("cols.latency")}</th>
                <th className="py-1">{t("cols.when")}</th>
              </tr>
            </thead>
            <tbody>
              {items.map((run) => {
                const checked = selected.includes(run.id);
                return (
                  <tr key={run.id} className="border-t border-border">
                    <td className="py-1 pr-2">
                      <input
                        type="checkbox"
                        aria-label={t("runs.select", { id: run.id })}
                        checked={checked}
                        disabled={run.status !== "done" || (!checked && selected.length >= MAX_COMPARE)}
                        onChange={() => toggle(run.id)}
                      />
                    </td>
                    <td className="py-1 pr-3">
                      <button
                        type="button"
                        className="text-accent underline"
                        onClick={() => setDetail(run.id)}
                      >
                        #{run.id}
                      </button>
                    </td>
                    <td className="py-1 pr-3">{statusLabel(run.status, t)}</td>
                    <td className="py-1 pr-3">
                      {run.dataset === "demo" || run.dataset === "gold"
                        ? t(`datasets.${run.dataset}`)
                        : run.dataset}
                    </td>
                    <td className="py-1 pr-3">{run.model ?? "–"}</td>
                    <td className="py-1 pr-3">{run.prompt_version ?? "–"}</td>
                    <td className="py-1 pr-3 tabular-nums">{run.tickets ?? "–"}</td>
                    <td className="py-1 pr-3 tabular-nums">{formatPercent(run.precision)}</td>
                    <td className="py-1 pr-3 tabular-nums">{formatPercent(run.recall)}</td>
                    <td className="py-1 pr-3 tabular-nums">{formatPercent(run.f1)}</td>
                    <td className="py-1 pr-3 tabular-nums">{formatUsd(run.cost_usd)}</td>
                    <td className="py-1 pr-3 tabular-nums">
                      {run.mean_latency_ms == null ? "–" : t("compare.latencyMs", { value: formatNumber(run.mean_latency_ms, 0) })}
                    </td>
                    <td className="py-1">{formatDateTime(run.created_at)}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        ) : null}
        {runs.hasNextPage ? (
          <button
            type="button"
            className="btn mt-3"
            disabled={runs.isFetchingNextPage}
            onClick={() => void runs.fetchNextPage()}
          >
            {t("runs.more")}
          </button>
        ) : null}
      </section>

      {comparing && selected.length >= 2 ? (
        <Compare ids={selected} onClose={() => setComparing(false)} />
      ) : null}
      {detail !== null ? <RunDetail id={detail} onClose={() => setDetail(null)} /> : null}
    </>
  );
}
