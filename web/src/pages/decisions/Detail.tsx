import { useQuery } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { Link, useParams } from "react-router";

import { api, unwrap, type Schemas } from "@/api/client";
import { useMe } from "@/auth";
import { Breakdown } from "@/components/Breakdown";
import { ConfirmDialog } from "@/components/ConfirmDialog";
import { PageHeader } from "@/components/PageHeader";
import { ScoreBadge } from "@/components/ScoreBadge";
import { ErrorState, Loading } from "@/components/States";
import { formatDateTime, formatNumber, formatPercent, formatUsd } from "@/lib/format";
import { hasRole } from "@/lib/roles";

import { DecisionActions } from "./DecisionActions";

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="card p-4">
      <h2 className="mb-3 text-base font-semibold">{title}</h2>
      {children}
    </section>
  );
}

function Fact({ label, value }: { label: string; value: ReactNode }) {
  return (
    <div className="flex justify-between gap-4 border-b border-border py-1.5 text-sm last:border-0">
      <dt className="text-muted">{label}</dt>
      <dd className="text-right">{value}</dd>
    </div>
  );
}

function History({ ticketId, isAdmin }: { ticketId: string; isAdmin: boolean }) {
  const { t } = useTranslation("decisions");
  const [unmasked, setUnmasked] = useState(false);
  const [asking, setAsking] = useState(false);
  const history = useQuery({
    queryKey: ["ticket-history", ticketId, unmasked],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/tickets/{ticket_id}/history", {
          params: { path: { ticket_id: ticketId }, query: unmasked ? { unmasked: true } : {} },
        }),
      ),
    // Unmasked text is fetched once per request (each fetch is audited) and
    // dropped as soon as nothing shows it. No background refetches.
    gcTime: unmasked ? 0 : undefined,
    staleTime: unmasked ? Infinity : undefined,
    refetchOnWindowFocus: !unmasked,
    refetchOnReconnect: !unmasked,
    refetchInterval: unmasked ? false : undefined,
    retry: false,
  });

  const roleLabel = (role: string) =>
    role === "customer" || role === "agent" || role === "system" ? t(`history.${role}`) : role;

  return (
    <Section title={t("detail.sections.history")}>
      {history.isPending ? (
        <p className="text-sm text-muted">{t("history.loading")}</p>
      ) : history.isError ? (
        <p role="alert" className="text-sm text-muted">
          {t("history.unavailable")}
        </p>
      ) : (
        <>
          <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
            <p className="text-sm text-muted">{unmasked ? t("history.unmasked") : t("history.masked")}</p>
            {isAdmin ? (
              <button type="button" className="btn" onClick={() => (unmasked ? setUnmasked(false) : setAsking(true))}>
                {unmasked ? t("history.hideUnmasked") : t("history.showUnmasked")}
              </button>
            ) : null}
          </div>
          <p className="text-sm font-medium">{history.data.subject}</p>
          {history.data.url && /^https?:\/\//.test(history.data.url) ? (
            <a
              className="text-sm text-accent hover:underline"
              href={history.data.url}
              target="_blank"
              rel="noreferrer noopener"
            >
              {t("detail.openInSource")}
            </a>
          ) : null}
          <p className="mb-3 text-xs text-muted">
            {[
              (history.data.transfers?.length ?? 0) > 0
                ? t("history.transfers", { count: history.data.transfers?.length })
                : null,
              (history.data.reopens?.length ?? 0) > 0
                ? t("history.reopens", { count: history.data.reopens?.length })
                : null,
            ]
              .filter(Boolean)
              .join(" · ")}
          </p>
          {(history.data.comments ?? []).length === 0 ? (
            <p className="text-sm text-muted">{t("history.empty")}</p>
          ) : (
            <ol className="space-y-3">
              {(history.data.comments ?? []).map((comment) => (
                <li key={comment.id} className="border-l-2 border-border pl-3 text-sm">
                  <p className="text-xs text-muted">
                    {roleLabel(comment.author_role)} · {formatDateTime(comment.created_at)}
                    {comment.public === false ? ` · ${t("history.private")}` : ""}
                    {comment.channel ? ` · ${comment.channel}` : ""}
                  </p>
                  <p className="whitespace-pre-wrap">{comment.body}</p>
                </li>
              ))}
            </ol>
          )}
        </>
      )}
      <ConfirmDialog
        open={asking}
        title={t("history.confirmTitle")}
        confirmLabel={t("history.confirmLabel")}
        danger
        onCancel={() => setAsking(false)}
        onConfirm={() => {
          setAsking(false);
          setUnmasked(true);
        }}
      >
        {t("history.confirmBody")}
      </ConfirmDialog>
    </Section>
  );
}

function Signals({ signals }: { signals: Schemas["Signals"] }) {
  const { t } = useTranslation("decisions");
  const yesNo = (value: boolean) => t(value ? "signals.yes" : "signals.no");
  return (
    <dl>
      <Fact label={t("signals.customerMessages")} value={signals.customer_message_count} />
      <Fact label={t("signals.transfers")} value={signals.transfer_count} />
      <Fact label={t("signals.repeatTopic")} value={yesNo(signals.repeat_topic_30d)} />
      <Fact label={t("signals.reopened")} value={yesNo(signals.reopened)} />
      <Fact label={t("signals.channelSwitch")} value={yesNo(signals.channel_switch)} />
      <Fact label={t("signals.maxWait")} value={t("signals.hours", { value: formatNumber(signals.max_wait_hours) })} />
    </dl>
  );
}

function Labels({ labels, detail }: { labels: Schemas["LLMLabels"]; detail: Schemas["DecisionDetail"] }) {
  const { t } = useTranslation("decisions");
  const d = detail.decision;
  return (
    <dl>
      <Fact label={t("labels.category")} value={t(`category.${labels.category}`)} />
      <Fact label={t("labels.impact")} value={t(`impact.${labels.business_impact}`)} />
      <Fact label={t("labels.frustration")} value={labels.frustration} />
      <Fact
        label={t("labels.repeating")}
        value={t(labels.customer_repeating_info ? "signals.yes" : "signals.no")}
      />
      <Fact label={t("labels.confidence")} value={formatPercent(labels.confidence)} />
      <Fact label={t("labels.reason")} value={labels.reason} />
      <Fact label={t("labels.model")} value={d.model ?? "–"} />
      <Fact label={t("labels.prompt")} value={d.prompt_version ?? "–"} />
      <Fact label={t("labels.latency")} value={detail.latency_ms === null ? "–" : `${detail.latency_ms} ms`} />
      <Fact label={t("labels.cost")} value={formatUsd(d.cost_usd)} />
    </dl>
  );
}

export default function DecisionDetail() {
  const { t } = useTranslation("decisions");
  const { id } = useParams();
  const me = useMe();
  const role = me.data?.user.role;

  const query = useQuery({
    queryKey: ["decision", id],
    queryFn: () =>
      unwrap(api.GET("/api/v1/decisions/{decision_id}", { params: { path: { decision_id: Number(id) } } })),
    enabled: id !== undefined && Number.isInteger(Number(id)),
  });

  if (query.isPending) return <Loading />;
  if (query.isError) return <ErrorState error={query.error} onRetry={() => void query.refetch()} />;

  const detail = query.data;
  const d = detail.decision;

  return (
    <>
      <PageHeader
        title={t("detailTitle", { id: d.id })}
        subtitle={
          <>
            <Link to="/decisions" className="text-accent hover:underline">
              {t("back")}
            </Link>
            {" · "}
            <Link to={`/decisions?ticket_id=${encodeURIComponent(d.ticket_id)}&all=true`} className="text-accent hover:underline">
              {t("detail.ticket", { id: d.ticket_id })}
            </Link>
          </>
        }
        actions={
          <span className="inline-flex items-center gap-2">
            <ScoreBadge score={d.ces} threshold={detail.threshold} />
            {d.uncertain ? <span className="badge bg-warning/15 text-warning">{t("badge.uncertain")}</span> : null}
          </span>
        }
      />
      <p className="mb-4 text-sm text-muted">
        {t("detail.mode", { mode: d.mode })} · {t("detail.scoredAt", { when: formatDateTime(d.created_at) })}
      </p>
      {d.status !== "scored" ? <p className="card mb-4 p-4 text-sm">{t("detail.unscored")}</p> : null}
      {detail.error ? <p className="card mb-4 p-4 text-sm text-danger">{t("detail.error", { message: detail.error })}</p> : null}

      <div className="grid gap-4 lg:grid-cols-2">
        {detail.breakdown.length > 0 ? (
          <Section title={t("detail.sections.breakdown")}>
            <Breakdown items={detail.breakdown} uncapped={detail.uncapped_score} ces={d.ces} />
          </Section>
        ) : null}
        {detail.signals ? (
          <Section title={t("detail.sections.signals")}>
            <Signals signals={detail.signals} />
          </Section>
        ) : null}
        {detail.labels ? (
          <Section title={t("detail.sections.labels")}>
            <Labels labels={detail.labels} detail={detail} />
          </Section>
        ) : null}
        <Section title={t("detail.sections.routing")}>
          <p className="text-sm">
            {d.escalation_reason ? t(`routing.${d.escalation_reason}`, d.escalation_reason) : "–"}
          </p>
          <p className="mt-1 text-sm text-muted">
            {t(d.written_to_source ? "routing_result.writtenToSource" : "routing_result.notWrittenToSource")} ·{" "}
            {t("routing_result.currentMode", { mode: detail.current_mode })}
          </p>
          {detail.notifications.length === 0 ? (
            <p className="mt-2 text-sm text-muted">{t("routing_result.noAlerts")}</p>
          ) : (
            <ul className="mt-2 space-y-1 text-sm">
              {detail.notifications.map((n) => (
                <li key={n.id}>
                  {t("routing_result.sentTo", { channel: n.channel })} · {formatDateTime(n.created_at)} ·{" "}
                  {t(`routing.${n.reason}`, n.reason)}
                </li>
              ))}
            </ul>
          )}
        </Section>
      </div>

      <div className="mt-4 space-y-4">
        <History ticketId={d.ticket_id} isAdmin={hasRole(role, "admin")} />
        <Section title={t("detail.sections.others")}>
          {detail.other_decisions.length === 0 ? (
            <p className="text-sm text-muted">{t("others.empty")}</p>
          ) : (
            <ul className="space-y-1 text-sm">
              {detail.other_decisions.map((other) => (
                <li key={other.id} className="flex items-center gap-2">
                  <Link to={`/decisions/${other.id}`} className="text-accent hover:underline">
                    #{other.id}
                  </Link>
                  <ScoreBadge score={other.ces} threshold={detail.threshold} />
                  <span className="text-muted">{formatDateTime(other.created_at)}</span>
                </li>
              ))}
            </ul>
          )}
        </Section>
        <Section title={t("detail.sections.corrections")}>
          {detail.corrections.length === 0 ? (
            <p className="text-sm text-muted">{t("corrections.empty")}</p>
          ) : (
            <ul className="space-y-2 text-sm">
              {detail.corrections.map((c) => (
                <li key={c.id}>
                  {t("corrections.line", {
                    from: formatNumber(c.old_score),
                    to: formatNumber(c.new_score),
                    who: c.corrected_by,
                    origin: c.origin,
                  })}
                  <span className="text-muted"> · {formatDateTime(c.created_at)}</span>
                  {c.note ? <p className="text-muted">{c.note}</p> : null}
                </li>
              ))}
            </ul>
          )}
        </Section>
        {hasRole(role, "lead") ? (
          <>
            <h2 className="sr-only">{t("detail.sections.actions")}</h2>
            <DecisionActions decision={d} />
          </>
        ) : null}
      </div>
    </>
  );
}
