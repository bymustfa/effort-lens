import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";

import { api, unwrap, type Schemas } from "@/api/client";
import { ConfirmDialog } from "@/components/ConfirmDialog";
import { PageHeader } from "@/components/PageHeader";
import { Empty, ErrorState, Loading } from "@/components/States";
import { formatNumber, formatRelative } from "@/lib/format";
import { LIVE_REFETCH_MS } from "@/queryClient";

type Decision = Schemas["DecisionSummary"];
type Resolve = Schemas["ResolveIn"];

export function UncertainRow({
  decision,
  onResolve,
  busy,
}: {
  decision: Decision;
  onResolve: (decision: Decision, body: Resolve) => void;
  busy: boolean;
}) {
  const { t } = useTranslation("uncertain");
  const [score, setScore] = useState("");
  const parsed = Number(score);
  const validScore = score !== "" && Number.isFinite(parsed) && parsed >= 1 && parsed <= 7;

  return (
    <li className="card p-4" data-testid={`uncertain-${decision.id}`}>
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <Link to={`/decisions/${decision.id}`} className="font-medium text-accent">
            #{decision.ticket_id}
          </Link>
          <p className="mt-1 text-sm text-muted">{decision.reason}</p>
          <p className="mt-1 text-xs text-muted">
            {decision.category ? `${decision.category} · ` : ""}
            {decision.confidence !== null
              ? `${t("confidence", { value: formatNumber(decision.confidence, 2) })} · `
              : ""}
            {t("waiting", { when: formatRelative(decision.created_at) })}
          </p>
        </div>
        <span className="badge bg-surface-2 tabular-nums" aria-label={t("score")}>
          {formatNumber(decision.ces)}
        </span>
      </div>
      <div className="mt-3 flex flex-wrap items-end gap-2">
        <button
          type="button"
          className="btn btn-primary"
          disabled={busy}
          onClick={() => onResolve(decision, { action: "high_alert" })}
        >
          {t("actions.high")}
        </button>
        <button
          type="button"
          className="btn"
          disabled={busy}
          onClick={() => onResolve(decision, { action: "normal" })}
        >
          {t("actions.normal")}
        </button>
        <label className="text-xs text-muted">
          {t("actions.scoreLabel")}
          <input
            className="input ml-2 w-20"
            type="number"
            min={1}
            max={7}
            step={0.1}
            value={score}
            onChange={(event) => setScore(event.target.value)}
          />
        </label>
        <button
          type="button"
          className="btn"
          disabled={busy || !validScore}
          onClick={() => onResolve(decision, { action: "score", score: parsed })}
        >
          {t("actions.set")}
        </button>
      </div>
    </li>
  );
}

export default function Page() {
  const { t } = useTranslation("uncertain");
  const { t: tc } = useTranslation();
  const client = useQueryClient();
  const [pendingHigh, setPendingHigh] = useState<Decision | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const stats = useQuery({
    queryKey: ["uncertain", "stats"],
    queryFn: () => unwrap(api.GET("/api/v1/corrections/uncertain/stats")),
    refetchInterval: LIVE_REFETCH_MS,
  });
  const list = useInfiniteQuery({
    queryKey: ["uncertain", "list"],
    queryFn: ({ pageParam }) =>
      unwrap(
        api.GET("/api/v1/corrections/uncertain", {
          params: { query: { cursor: pageParam, limit: 25 } },
        }),
      ),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (last) => last.next_cursor ?? undefined,
    refetchInterval: LIVE_REFETCH_MS,
  });

  const resolve = useMutation({
    mutationFn: ({ decision, body }: { decision: Decision; body: Resolve }) =>
      unwrap(
        api.POST("/api/v1/corrections/decisions/{decision_id}/resolve", {
          params: { path: { decision_id: decision.id } },
          body,
        }),
      ),
    onSuccess: (result) => {
      setNotice(result.notify_queued ? t("alertQueued") : t("saved"));
      setPendingHigh(null);
      void client.invalidateQueries({ queryKey: ["uncertain"] });
      void client.invalidateQueries({ queryKey: ["corrections"] });
    },
    onError: () => setPendingHigh(null),
  });

  const items = list.data?.pages.flatMap((page) => page.items) ?? [];

  const onResolve = (decision: Decision, body: Resolve) => {
    setNotice(null);
    if (body.action === "high_alert") setPendingHigh(decision);
    else resolve.mutate({ decision, body });
  };

  return (
    <>
      <PageHeader title={tc("nav.uncertain")} subtitle={t("subtitle")} />
      <dl className="mb-4 grid grid-cols-2 gap-3 sm:max-w-md">
        <div className="card p-3">
          <dt className="text-xs text-muted">{t("count")}</dt>
          <dd className="text-xl font-semibold tabular-nums">{stats.data?.count ?? "–"}</dd>
        </div>
        <div className="card p-3">
          <dt className="text-xs text-muted">{t("avgWait")}</dt>
          <dd className="text-xl font-semibold tabular-nums">
            {stats.data?.avg_wait_hours != null
              ? t("hours", { value: formatNumber(stats.data.avg_wait_hours) })
              : "–"}
          </dd>
        </div>
      </dl>
      {notice ? (
        <p role="status" className="mb-3 text-sm text-success">
          {notice}
        </p>
      ) : null}
      {resolve.isError ? (
        <div className="mb-3">
          <ErrorState error={resolve.error} />
        </div>
      ) : null}
      {list.isPending ? (
        <Loading />
      ) : list.isError ? (
        <ErrorState error={list.error} onRetry={() => void list.refetch()} />
      ) : items.length === 0 ? (
        <Empty>{t("empty")}</Empty>
      ) : (
        <ul className="space-y-3">
          {items.map((decision) => (
            <UncertainRow
              key={decision.id}
              decision={decision}
              busy={resolve.isPending}
              onResolve={onResolve}
            />
          ))}
        </ul>
      )}
      {list.hasNextPage ? (
        <button
          type="button"
          className="btn mt-4"
          disabled={list.isFetchingNextPage}
          onClick={() => void list.fetchNextPage()}
        >
          {t("actions.more")}
        </button>
      ) : null}
      <ConfirmDialog
        open={pendingHigh !== null}
        title={t("confirmHigh.title")}
        confirmLabel={t("confirmHigh.confirm")}
        busy={resolve.isPending}
        onCancel={() => setPendingHigh(null)}
        onConfirm={() =>
          pendingHigh && resolve.mutate({ decision: pendingHigh, body: { action: "high_alert" } })
        }
      >
        {t("confirmHigh.body", { ticket: pendingHigh?.ticket_id ?? "" })}
      </ConfirmDialog>
    </>
  );
}
