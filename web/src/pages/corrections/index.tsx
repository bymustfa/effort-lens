import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import type { ColumnDef } from "@tanstack/react-table";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";

import { api, unwrap, type Schemas } from "@/api/client";
import { useMe } from "@/auth";
import { DataTable } from "@/components/DataTable";
import { PageHeader } from "@/components/PageHeader";
import { Empty, ErrorState, Loading } from "@/components/States";
import { formatDateTime, formatNumber } from "@/lib/format";
import { hasRole } from "@/lib/roles";
import { LIVE_REFETCH_MS } from "@/queryClient";

type Correction = Schemas["CorrectionOut"];
type Audit = Schemas["AuditOut"];

function Summary() {
  const { t } = useTranslation("corrections");
  const summary = useQuery({
    queryKey: ["corrections", "summary"],
    queryFn: () => unwrap(api.GET("/api/v1/corrections/summary")),
    refetchInterval: LIVE_REFETCH_MS,
  });
  if (!summary.data) return null;
  const s = summary.data;
  const tiles: [string, number][] = [
    [t("summary.total"), s.total],
    [t("summary.raised"), s.raised],
    [t("summary.lowered"), s.lowered],
    [t("summary.confirmed"), s.confirmed],
  ];
  return (
    <section className="mb-6 space-y-3">
      <dl className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        {tiles.map(([label, value]) => (
          <div key={label} className="card p-3">
            <dt className="text-xs text-muted">{label}</dt>
            <dd className="text-xl font-semibold tabular-nums">{value}</dd>
          </div>
        ))}
      </dl>
      <div className="grid gap-3 sm:grid-cols-2">
        {(
          [
            [t("summary.byCategory"), s.by_category],
            [t("summary.byUser"), s.by_user],
          ] as const
        ).map(([title, rows]) => (
          <div key={title} className="card p-3">
            <h2 className="text-sm font-medium">{title}</h2>
            <ul className="mt-2 text-sm text-muted">
              {rows.map((row) => (
                <li key={row.key} className="flex justify-between">
                  <span>{row.key}</span>
                  <span className="tabular-nums">{row.count}</span>
                </li>
              ))}
            </ul>
          </div>
        ))}
      </div>
    </section>
  );
}

function CorrectionsTable() {
  const { t } = useTranslation("corrections");
  const [ticket, setTicket] = useState("");
  const [origin, setOrigin] = useState("");
  const list = useInfiniteQuery({
    queryKey: ["corrections", "list", ticket, origin],
    queryFn: ({ pageParam }) =>
      unwrap(
        api.GET("/api/v1/corrections", {
          params: {
            query: {
              cursor: pageParam,
              limit: 50,
              ticket_id: ticket || undefined,
              origin: origin || undefined,
            },
          },
        }),
      ),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (last) => last.next_cursor ?? undefined,
    refetchInterval: LIVE_REFETCH_MS,
  });

  const columns: ColumnDef<Correction>[] = [
    {
      header: t("cols.when"),
      accessorKey: "created_at",
      cell: ({ row }) => formatDateTime(row.original.created_at),
    },
    {
      header: t("cols.ticket"),
      accessorKey: "ticket_id",
      cell: ({ row }) => (
        <Link to={`/decisions/${row.original.decision_id}`} className="text-accent">
          #{row.original.ticket_id}
        </Link>
      ),
    },
    {
      header: t("cols.change"),
      id: "change",
      enableSorting: false,
      cell: ({ row }) =>
        `${formatNumber(row.original.old_score)} → ${formatNumber(row.original.new_score)}`,
    },
    { header: t("cols.by"), accessorKey: "corrected_by" },
    { header: t("cols.origin"), accessorKey: "origin" },
    { header: t("cols.note"), accessorKey: "note", enableSorting: false },
  ];

  const items = list.data?.pages.flatMap((page) => page.items) ?? [];
  return (
    <section>
      <div className="mb-3 flex flex-wrap gap-3">
        <label className="text-sm">
          {t("filters.ticket")}
          <input
            className="input ml-2 w-32"
            value={ticket}
            onChange={(event) => setTicket(event.target.value.trim())}
          />
        </label>
        <label className="text-sm">
          {t("filters.origin")}
          <select
            className="input ml-2"
            value={origin}
            onChange={(event) => setOrigin(event.target.value)}
          >
            <option value="">{t("filters.all")}</option>
            <option value="slack">{t("filters.slack")}</option>
            <option value="web">{t("filters.web")}</option>
          </select>
        </label>
      </div>
      {list.isPending ? (
        <Loading />
      ) : list.isError ? (
        <ErrorState error={list.error} onRetry={() => void list.refetch()} />
      ) : (
        <DataTable data={items} columns={columns} empty={t("empty")} />
      )}
      {list.hasNextPage ? (
        <button
          type="button"
          className="btn mt-3"
          disabled={list.isFetchingNextPage}
          onClick={() => void list.fetchNextPage()}
        >
          {t("more")}
        </button>
      ) : null}
    </section>
  );
}

function AuditTable() {
  const { t } = useTranslation("corrections");
  const [action, setAction] = useState("");
  const list = useInfiniteQuery({
    queryKey: ["corrections", "audit", action],
    queryFn: ({ pageParam }) =>
      unwrap(
        api.GET("/api/v1/corrections/audit", {
          params: { query: { cursor: pageParam, limit: 50, action: action || undefined } },
        }),
      ),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (last) => last.next_cursor ?? undefined,
  });

  const columns: ColumnDef<Audit>[] = [
    {
      header: t("audit.cols.when"),
      accessorKey: "created_at",
      cell: ({ row }) => formatDateTime(row.original.created_at),
    },
    { header: t("audit.cols.actor"), accessorKey: "actor" },
    { header: t("audit.cols.action"), accessorKey: "action" },
    { header: t("audit.cols.target"), accessorKey: "target" },
    {
      header: t("audit.cols.change"),
      id: "change",
      enableSorting: false,
      cell: ({ row }) => (
        <code className="text-xs break-all">
          {JSON.stringify(row.original.before)} → {JSON.stringify(row.original.after)}
        </code>
      ),
    },
  ];
  const items = list.data?.pages.flatMap((page) => page.items) ?? [];

  return (
    <section className="mt-10">
      <h2 className="text-lg font-semibold">{t("audit.title")}</h2>
      <p className="mb-3 text-sm text-muted">{t("audit.subtitle")}</p>
      <label className="mb-3 block text-sm">
        {t("audit.action")}
        <input
          className="input ml-2 w-40"
          value={action}
          onChange={(event) => setAction(event.target.value.trim())}
        />
      </label>
      {list.isPending ? (
        <Loading />
      ) : list.isError ? (
        <ErrorState error={list.error} onRetry={() => void list.refetch()} />
      ) : (
        <DataTable data={items} columns={columns} empty={t("audit.empty")} />
      )}
      {list.hasNextPage ? (
        <button
          type="button"
          className="btn mt-3"
          disabled={list.isFetchingNextPage}
          onClick={() => void list.fetchNextPage()}
        >
          {t("more")}
        </button>
      ) : null}
    </section>
  );
}

export default function Page() {
  const { t } = useTranslation("corrections");
  const { t: tc } = useTranslation();
  const me = useMe();
  const role = me.data?.user.role;

  return (
    <>
      <PageHeader title={tc("nav.corrections")} subtitle={t("subtitle")} />
      {me.isPending ? (
        <Loading />
      ) : !hasRole(role, "lead") ? (
        <Empty>{t("leadOnly")}</Empty>
      ) : (
        <>
          <Summary />
          <CorrectionsTable />
          {hasRole(role, "admin") ? <AuditTable /> : null}
        </>
      )}
    </>
  );
}
