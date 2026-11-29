import type { ColumnDef } from "@tanstack/react-table";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";

import type { Schemas } from "@/api/client";
import { DataTable } from "@/components/DataTable";
import { formatDateTime } from "@/lib/format";

type Simulation = Schemas["SimulationOut"];
type Change = Schemas["SimChange"];

function Stat({ label, value }: { label: string; value: number }) {
  return (
    <div className="card p-3">
      <dt className="text-xs text-muted">{label}</dt>
      <dd className="mt-1 text-xl font-semibold">{value}</dd>
    </div>
  );
}

/** What the candidate rules would have changed over the replayed window. */
export function Simulation({ result }: { result: Simulation }) {
  const { t } = useTranslation("settings");
  const { summary } = result;

  const alertText = (outcome: Change["before"]) =>
    outcome.notify ? outcome.channels.join(", ") : t("simulation.noAlert");

  const columns: ColumnDef<Change>[] = [
    {
      header: t("simulation.columns.ticket"),
      accessorKey: "ticket_id",
      cell: ({ row }) => (
        <Link className="text-accent underline" to={`/decisions/${row.original.decision_id}`}>
          {row.original.ticket_id}
        </Link>
      ),
    },
    {
      header: t("simulation.columns.when"),
      accessorKey: "created_at",
      cell: ({ row }) => formatDateTime(row.original.created_at),
    },
    {
      header: t("simulation.columns.score"),
      id: "score",
      accessorFn: (row) => row.after.ces - row.before.ces,
      cell: ({ row }) => `${row.original.before.ces.toFixed(2)} → ${row.original.after.ces.toFixed(2)}`,
    },
    {
      header: t("simulation.columns.alert"),
      id: "alert",
      enableSorting: false,
      cell: ({ row }) => `${alertText(row.original.before)} → ${alertText(row.original.after)}`,
    },
  ];

  return (
    <section className="card p-4" aria-labelledby="simulation-title">
      <h2 id="simulation-title" className="text-base font-semibold">
        {t("simulation.title")}
      </h2>
      <p className="mt-1 text-sm text-muted">
        {t("simulation.summaryLine", { days: result.days, count: summary.evaluated })}
      </p>
      <dl className="mt-3 grid grid-cols-2 gap-3 md:grid-cols-4">
        <Stat label={t("simulation.stats.scoreChanged")} value={summary.score_changed} />
        <Stat label={t("simulation.stats.newlyAlerting")} value={summary.newly_alerting} />
        <Stat label={t("simulation.stats.noLongerAlerting")} value={summary.no_longer_alerting} />
        <Stat label={t("simulation.stats.channelsChanged")} value={summary.channels_changed} />
      </dl>
      <p className="mt-3 text-sm">
        {t("simulation.alerts", { before: summary.alerts_before, after: summary.alerts_after })}
      </p>
      {result.skipped_unscored + result.skipped_no_result > 0 ? (
        <p className="mt-1 text-xs text-muted">
          {t("simulation.skipped", {
            unscored: result.skipped_unscored,
            noResult: result.skipped_no_result,
          })}
        </p>
      ) : null}
      {result.truncated ? (
        <p role="note" className="mt-1 text-xs text-warning">
          {t("simulation.truncated")}
        </p>
      ) : null}
      <div className="mt-4 overflow-x-auto">
        <DataTable data={result.changes} columns={columns} empty={t("simulation.none")} />
      </div>
      {result.changes_total > result.changes.length ? (
        <p className="mt-2 text-xs text-muted">
          {t("simulation.more", { shown: result.changes.length, total: result.changes_total })}
        </p>
      ) : null}
    </section>
  );
}
