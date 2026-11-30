import { useInfiniteQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import type { ColumnDef } from "@tanstack/react-table";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { api, unwrap, type Schemas } from "@/api/client";
import { useMe } from "@/auth";
import { ConfirmDialog } from "@/components/ConfirmDialog";
import { DataTable } from "@/components/DataTable";
import { PageHeader } from "@/components/PageHeader";
import { ErrorState, Loading } from "@/components/States";
import { formatDateTime, formatRelative } from "@/lib/format";
import { hasRole } from "@/lib/roles";
import { LIVE_REFETCH_MS } from "@/queryClient";

type Job = Schemas["JobOut"];
const STATUSES = ["pending", "running", "done", "failed", "cancelled"] as const;
const KINDS = ["score", "eval", "notify"] as const;

const TONE: Record<string, string> = {
  pending: "bg-warning/10 text-warning",
  running: "bg-accent/10 text-accent",
  done: "bg-success/10 text-success",
  failed: "bg-danger/10 text-danger",
  cancelled: "bg-surface-2 text-muted",
};

export default function Page() {
  const { t } = useTranslation("jobs");
  const client = useQueryClient();
  const me = useMe();
  const isAdmin = hasRole(me.data?.user.role, "admin");
  const [status, setStatus] = useState("");
  const [kind, setKind] = useState("");
  const [cancelling, setCancelling] = useState<Job | null>(null);

  const list = useInfiniteQuery({
    queryKey: ["jobs", status, kind],
    queryFn: ({ pageParam }) =>
      unwrap(
        api.GET("/api/v1/jobs", {
          params: {
            query: {
              cursor: pageParam,
              limit: 50,
              status: (status || undefined) as (typeof STATUSES)[number] | undefined,
              kind: (kind || undefined) as (typeof KINDS)[number] | undefined,
            },
          },
        }),
      ),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (last) => last.next_cursor ?? undefined,
    refetchInterval: LIVE_REFETCH_MS,
  });

  const refresh = () => client.invalidateQueries({ queryKey: ["jobs"] });
  const retry = useMutation({
    mutationFn: (id: number) =>
      unwrap(api.POST("/api/v1/jobs/{job_id}/retry", { params: { path: { job_id: id } } })),
    onSuccess: refresh,
  });
  const retryAll = useMutation({
    mutationFn: () => unwrap(api.POST("/api/v1/jobs/retry-failed")),
    onSuccess: refresh,
  });
  const cancel = useMutation({
    mutationFn: (id: number) =>
      unwrap(api.POST("/api/v1/jobs/{job_id}/cancel", { params: { path: { job_id: id } } })),
    onSuccess: refresh,
    onSettled: () => setCancelling(null),
  });

  const columns: ColumnDef<Job>[] = [
    { header: t("cols.id"), accessorKey: "id" },
    { header: t("cols.kind"), accessorKey: "kind" },
    { header: t("cols.ticket"), accessorKey: "ticket_id", cell: ({ row }) => row.original.ticket_id ?? "–" },
    {
      header: t("cols.status"),
      accessorKey: "status",
      cell: ({ row }) => (
        <span className={`badge badge-dot ${TONE[row.original.status] ?? ""}`}>
          {t(`status.${row.original.status}`, row.original.status)}
        </span>
      ),
    },
    {
      header: t("cols.attempts"),
      id: "attempts",
      cell: ({ row }) => `${row.original.attempts}/${row.original.max_attempts}`,
    },
    {
      header: t("cols.created"),
      accessorKey: "created_at",
      cell: ({ row }) => formatDateTime(row.original.created_at),
    },
    {
      header: t("cols.error"),
      accessorKey: "last_error",
      enableSorting: false,
      cell: ({ row }) =>
        row.original.last_error ? (
          <code className="text-xs break-all">{row.original.last_error}</code>
        ) : (
          "–"
        ),
    },
    ...(isAdmin
      ? [
          {
            header: t("cols.actions"),
            id: "actions",
            enableSorting: false,
            cell: ({ row }) =>
              row.original.status === "failed" ? (
                <button
                  type="button"
                  className="btn"
                  disabled={retry.isPending}
                  onClick={() => retry.mutate(row.original.id)}
                >
                  {t("retry")}
                </button>
              ) : row.original.status === "pending" ? (
                <button type="button" className="btn" onClick={() => setCancelling(row.original)}>
                  {t("cancel")}
                </button>
              ) : null,
          } satisfies ColumnDef<Job>,
        ]
      : []),
  ];

  const first = list.data?.pages[0];
  const items = list.data?.pages.flatMap((page) => page.items) ?? [];
  const mutationError = retry.error ?? retryAll.error ?? cancel.error;

  return (
    <>
      <PageHeader
        title={t("title")}
        subtitle={t("subtitle")}
        actions={
          isAdmin ? (
            <button
              type="button"
              className="btn"
              disabled={retryAll.isPending || !first?.counts.failed}
              onClick={() => retryAll.mutate()}
            >
              {t("retryFailed")}
            </button>
          ) : null
        }
      />
      {first ? (
        <section className="mb-6">
          <dl className="grid grid-cols-2 gap-3 sm:grid-cols-5">
            {STATUSES.map((s) => (
              <div key={s} className="card p-3">
                <dt className="text-xs text-muted">{t(`status.${s}`)}</dt>
                <dd className="text-xl font-medium tabular-nums">{first.counts[s]}</dd>
              </div>
            ))}
          </dl>
          {first.oldest_pending_at ? (
            <p className="mt-2 text-sm text-muted">
              {t("oldestPending", { age: formatRelative(first.oldest_pending_at) })}
            </p>
          ) : null}
        </section>
      ) : null}
      <div className="mb-3 flex flex-wrap gap-3">
        <label className="text-sm">
          {t("filters.status")}
          <select className="input ml-2" value={status} onChange={(e) => setStatus(e.target.value)}>
            <option value="">{t("filters.all")}</option>
            {STATUSES.map((s) => (
              <option key={s} value={s}>
                {t(`status.${s}`)}
              </option>
            ))}
          </select>
        </label>
        <label className="text-sm">
          {t("filters.kind")}
          <select className="input ml-2" value={kind} onChange={(e) => setKind(e.target.value)}>
            <option value="">{t("filters.all")}</option>
            {KINDS.map((k) => (
              <option key={k} value={k}>
                {k}
              </option>
            ))}
          </select>
        </label>
      </div>
      {mutationError ? (
        <div className="mb-3">
          <ErrorState error={mutationError} />
        </div>
      ) : null}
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
      <ConfirmDialog
        open={cancelling !== null}
        title={t("cancelTitle")}
        confirmLabel={t("cancel")}
        danger
        busy={cancel.isPending}
        onConfirm={() => cancelling && cancel.mutate(cancelling.id)}
        onCancel={() => setCancelling(null)}
      >
        {t("cancelBody", { id: cancelling?.id, ticket: cancelling?.ticket_id ?? "–" })}
      </ConfirmDialog>
    </>
  );
}
