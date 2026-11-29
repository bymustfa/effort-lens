import { useInfiniteQuery } from "@tanstack/react-query";
import type { ColumnDef } from "@tanstack/react-table";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";

import { api, unwrap, type Schemas } from "@/api/client";
import { DataTable } from "@/components/DataTable";
import { PageHeader } from "@/components/PageHeader";
import { ErrorState, Loading } from "@/components/States";
import { formatDateTime, formatNumber } from "@/lib/format";

type Notification = Schemas["NotificationOut"];

/** A date input value (YYYY-MM-DD) as the start or end of that local day, in ISO. */
function dayBound(value: string, end: boolean): string | undefined {
  if (!value) return undefined;
  return new Date(`${value}T${end ? "23:59:59.999" : "00:00:00"}`).toISOString();
}

export default function Page() {
  const { t } = useTranslation("notifications");
  const [channel, setChannel] = useState("");
  const [ticket, setTicket] = useState("");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");

  const list = useInfiniteQuery({
    queryKey: ["notifications", channel, ticket, from, to],
    queryFn: ({ pageParam }) =>
      unwrap(
        api.GET("/api/v1/notifications", {
          params: {
            query: {
              cursor: pageParam,
              limit: 50,
              channel: channel || undefined,
              ticket_id: ticket || undefined,
              from: dayBound(from, false),
              to: dayBound(to, true),
            },
          },
        }),
      ),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (last) => last.next_cursor ?? undefined,
  });

  const columns: ColumnDef<Notification>[] = [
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
    { header: t("cols.channel"), accessorKey: "channel" },
    {
      header: t("cols.score"),
      accessorKey: "score",
      cell: ({ row }) => formatNumber(row.original.score),
    },
    {
      header: t("cols.reason"),
      accessorKey: "reason",
      cell: ({ row }) => t(`reason.${row.original.reason}`, row.original.reason),
    },
  ];

  const items = list.data?.pages.flatMap((page) => page.items) ?? [];
  return (
    <>
      <PageHeader title={t("title")} subtitle={t("subtitle")} />
      <div className="mb-3 flex flex-wrap gap-3">
        <label className="text-sm">
          {t("filters.channel")}
          <input
            className="input ml-2 w-44"
            value={channel}
            onChange={(e) => setChannel(e.target.value.trim())}
          />
        </label>
        <label className="text-sm">
          {t("filters.ticket")}
          <input
            className="input ml-2 w-32"
            value={ticket}
            onChange={(e) => setTicket(e.target.value.trim())}
          />
        </label>
        <label className="text-sm">
          {t("filters.from")}
          <input
            type="date"
            className="input ml-2"
            value={from}
            onChange={(e) => setFrom(e.target.value)}
          />
        </label>
        <label className="text-sm">
          {t("filters.to")}
          <input
            type="date"
            className="input ml-2"
            value={to}
            onChange={(e) => setTo(e.target.value)}
          />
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
    </>
  );
}
