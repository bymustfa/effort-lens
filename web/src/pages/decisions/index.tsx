import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import type { ColumnDef } from "@tanstack/react-table";
import { useMemo } from "react";
import { useTranslation } from "react-i18next";
import { Link, useNavigate, useSearchParams } from "react-router";

import { api, unwrap, type Schemas } from "@/api/client";
import { DataTable } from "@/components/DataTable";
import { PageHeader } from "@/components/PageHeader";
import { ScoreBadge } from "@/components/ScoreBadge";
import { ErrorState, Loading } from "@/components/States";
import { TEXT_FILTERS, TEXT_LABELS, TRI_FILTERS, filtersFromParams } from "./filters";
import { formatPercent, formatRelative } from "@/lib/format";

type Row = Schemas["DecisionSummary"];

const CATEGORIES = ["billing", "hardware", "onboarding", "software", "other"] as const;
const IMPACTS = ["none", "degraded", "blocked"] as const;
const MODES = ["dry-run", "shadow", "live"] as const;
const PAGE_SIZE = 50;

export default function Page() {
  const { t } = useTranslation("decisions");
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const query = useMemo(() => filtersFromParams(params), [params]);

  const list = useInfiniteQuery({
    queryKey: ["decisions", query],
    initialPageParam: undefined as string | undefined,
    queryFn: ({ pageParam }) =>
      unwrap(
        api.GET("/api/v1/decisions", {
          params: { query: { ...query, limit: PAGE_SIZE, cursor: pageParam } },
        }),
      ),
    getNextPageParam: (last) => last.next_cursor ?? undefined,
  });
  // Only for colouring scores against the current threshold.
  const overview = useQuery({
    queryKey: ["stats", "overview", 1],
    queryFn: () => unwrap(api.GET("/api/v1/stats/overview", { params: { query: { days: 1 } } })),
  });
  const threshold = overview.data?.threshold ?? 5;

  const set = (key: string, value: string) => {
    const next = new URLSearchParams(params);
    if (value) next.set(key, value);
    else next.delete(key);
    setParams(next, { replace: true });
  };

  const columns = useMemo<ColumnDef<Row>[]>(
    () => [
      {
        id: "ticket",
        header: t("list.columns.ticket"),
        accessorKey: "ticket_id",
        cell: ({ row }) => (
          <Link
            to={`/decisions/${row.original.id}`}
            className="text-accent hover:underline"
            onClick={(event) => event.stopPropagation()}
          >
            {row.original.ticket_id}
          </Link>
        ),
      },
      {
        id: "score",
        header: t("list.columns.score"),
        accessorKey: "ces",
        cell: ({ row }) => (
          <span className="inline-flex items-center gap-1">
            <ScoreBadge score={row.original.ces} threshold={threshold} />
            {row.original.uncertain ? (
              <span className="badge bg-warning/10 text-warning">{t("badge.uncertain")}</span>
            ) : null}
          </span>
        ),
      },
      {
        id: "category",
        meta: { className: "hidden lg:table-cell" },
        header: t("list.columns.category"),
        accessorKey: "category",
        cell: ({ row }) => (row.original.category ? t(`category.${row.original.category}`) : "–"),
      },
      {
        id: "impact",
        meta: { className: "hidden lg:table-cell" },
        header: t("list.columns.impact"),
        accessorKey: "business_impact",
        cell: ({ row }) => (row.original.business_impact ? t(`impact.${row.original.business_impact}`) : "–"),
      },
      {
        id: "confidence",
        meta: { className: "hidden lg:table-cell" },
        header: t("list.columns.confidence"),
        accessorKey: "confidence",
        cell: ({ row }) => formatPercent(row.original.confidence),
      },
      {
        id: "status",
        meta: { className: "hidden lg:table-cell" },
        header: t("list.columns.status"),
        accessorKey: "status",
        cell: ({ row }) => t(`status.${row.original.status === "scored" ? "scored" : "unscored"}`),
      },
      {
        id: "reason",
        header: t("list.columns.reason"),
        accessorKey: "escalation_reason",
        enableSorting: false,
        cell: ({ row }) => (
          <span className="block min-w-24 max-w-72 whitespace-normal">
            {row.original.escalation_reason ? t(`routing.${row.original.escalation_reason}`, row.original.escalation_reason) : "–"}
          </span>
        ),
      },
      {
        id: "when",
        header: t("list.columns.when"),
        accessorKey: "created_at",
        cell: ({ row }) => <span className="block whitespace-normal">{formatRelative(row.original.created_at)}</span>,
      },
    ],
    [t, threshold],
  );

  const rows = list.data?.pages.flatMap((page) => page.items) ?? [];
  const exportQuery = new URLSearchParams(
    Object.entries(query).map(([key, value]) => [key, String(value)]),
  ).toString();

  return (
    <>
      <PageHeader
        title={t("title")}
        subtitle={t("subtitle")}
        actions={
          <a className="btn" href={`/api/v1/decisions/export.csv${exportQuery ? `?${exportQuery}` : ""}`} download>
            {t("list.exportCsv")}
          </a>
        }
      />
      <form className="card mb-4 grid gap-x-3 gap-y-2 p-3 sm:grid-cols-3 lg:grid-cols-6" onSubmit={(event) => event.preventDefault()}>
        {TEXT_FILTERS.map((key) => (
          <label key={key} className="text-xs text-muted">
            {t(`filters.${TEXT_LABELS[key]}`)}
            <input
              className="input mt-1 w-full"
              type={key === "since" || key === "until" ? "date" : key.endsWith("ces") ? "number" : "text"}
              step={key.endsWith("ces") ? 0.1 : undefined}
              value={params.get(key) ?? ""}
              onChange={(event) => set(key, event.target.value)}
            />
          </label>
        ))}
        <label className="text-xs text-muted">
          {t("filters.category")}
          <select className="input mt-1 w-full" value={params.get("category") ?? ""} onChange={(event) => set("category", event.target.value)}>
            <option value="">{t("filters.any")}</option>
            {CATEGORIES.map((value) => (
              <option key={value} value={value}>
                {t(`category.${value}`)}
              </option>
            ))}
          </select>
        </label>
        <label className="text-xs text-muted">
          {t("filters.impact")}
          <select className="input mt-1 w-full" value={params.get("impact") ?? ""} onChange={(event) => set("impact", event.target.value)}>
            <option value="">{t("filters.any")}</option>
            {IMPACTS.map((value) => (
              <option key={value} value={value}>
                {t(`impact.${value}`)}
              </option>
            ))}
          </select>
        </label>
        <label className="text-xs text-muted">
          {t("filters.mode")}
          <select className="input mt-1 w-full" value={params.get("mode") ?? ""} onChange={(event) => set("mode", event.target.value)}>
            <option value="">{t("filters.any")}</option>
            {MODES.map((value) => (
              <option key={value} value={value}>
                {value}
              </option>
            ))}
          </select>
        </label>
        {TRI_FILTERS.map((key) => (
          <label key={key} className="text-xs text-muted">
            {t(`filters.${key}`)}
            <select className="input mt-1 w-full" value={params.get(key) ?? ""} onChange={(event) => set(key, event.target.value)}>
              <option value="">{t("filters.any")}</option>
              <option value="true">{t("filters.yes")}</option>
              <option value="false">{t("filters.no")}</option>
            </select>
          </label>
        ))}
        <label className="flex items-center gap-2 self-end pb-2 text-sm sm:col-span-2">
          <input
            type="checkbox"
            checked={params.get("all") === "true"}
            onChange={(event) => set("all", event.target.checked ? "true" : "")}
          />
          {t("filters.allDecisions")}
        </label>
        {params.size > 0 ? (
          <button type="button" className="btn justify-self-start" onClick={() => setParams({}, { replace: true })}>
            {t("list.clear")}
          </button>
        ) : null}
      </form>

      {list.isPending ? (
        <Loading />
      ) : list.isError ? (
        <ErrorState error={list.error} onRetry={() => void list.refetch()} />
      ) : (
        <>
          <DataTable
            data={rows}
            columns={columns}
            empty={t("list.empty")}
            nowrap
            onRowClick={(row) => void navigate(`/decisions/${row.id}`)}
          />
          {list.hasNextPage ? (
            <div className="mt-4 flex justify-center">
              <button type="button" className="btn" disabled={list.isFetchingNextPage} onClick={() => void list.fetchNextPage()}>
                {t("list.loadMore")}
              </button>
            </div>
          ) : null}
        </>
      )}
    </>
  );
}
