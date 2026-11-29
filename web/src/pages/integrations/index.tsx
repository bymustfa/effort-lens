import { useMutation, useQuery } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";

import { api, unwrap, type Schemas } from "@/api/client";
import { PageHeader } from "@/components/PageHeader";
import { ErrorState, Loading } from "@/components/States";
import { formatDateTime, formatNumber, formatPercent, formatRelative, formatUsd } from "@/lib/format";
import { LIVE_REFETCH_MS } from "@/queryClient";

type Check = Schemas["IntegrationCheck"];

function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex justify-between gap-3 py-1 text-sm">
      <dt className="text-muted">{label}</dt>
      <dd className="text-right">{children}</dd>
    </div>
  );
}

function Flag({ on, yes, no }: { on: boolean; yes: string; no: string }) {
  return <span className={`badge ${on ? "bg-success/15 text-success" : "bg-danger/15 text-danger"}`}>{on ? yes : no}</span>;
}

function Card({ title, children, footer }: { title: string; children: ReactNode; footer?: ReactNode }) {
  return (
    <section className="card p-4">
      <h2 className="mb-2 text-base font-semibold">{title}</h2>
      <dl>{children}</dl>
      {footer ? <div className="mt-3">{footer}</div> : null}
    </section>
  );
}

function CheckNow({ name }: { name: "zendesk" | "slack" }) {
  const { t } = useTranslation("integrations");
  const check = useMutation({
    mutationFn: () =>
      unwrap(api.POST("/api/v1/integrations/{name}/test", { params: { path: { name } } })),
  });
  const result: Check | undefined = check.data;
  // Slack reports one entry per channel; list the ones the bot cannot reach.
  const channels = (result?.details?.channels ?? []) as { channel: string; ok: boolean; error?: string }[];
  const unreachable = channels.filter((c) => !c.ok);
  return (
    <div>
      <button type="button" className="btn" disabled={check.isPending} onClick={() => check.mutate()}>
        {check.isPending ? t("checking") : t("checkNow")}
      </button>
      {check.isError ? (
        <p role="alert" className="mt-2 text-sm text-danger">
          {check.error.message}
        </p>
      ) : null}
      {result ? (
        <p role="status" className={`mt-2 text-sm ${result.ok ? "text-success" : "text-danger"}`}>
          {result.ok ? t("checkOk") : (result.error ?? t("checkFailed"))}
        </p>
      ) : null}
      {unreachable.length > 0 ? (
        <ul className="mt-1 text-sm text-danger">
          {unreachable.map((c) => (
            <li key={c.channel}>
              {c.channel}: {c.error}
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}

export default function Page() {
  const { t } = useTranslation("integrations");
  const status = useQuery({
    queryKey: ["integrations", "status"],
    queryFn: () => unwrap(api.GET("/api/v1/integrations/status")),
    refetchInterval: LIVE_REFETCH_MS,
  });
  const yes = t("yes");
  const no = t("no");

  return (
    <>
      <PageHeader title={t("title")} subtitle={t("subtitle")} />
      {status.isPending ? (
        <Loading />
      ) : status.isError ? (
        <ErrorState error={status.error} onRetry={() => void status.refetch()} />
      ) : (
        <>
          <div className="grid gap-4 md:grid-cols-2">
            <Card title={t("zendesk.title")} footer={<CheckNow name="zendesk" />}>
              <Row label={t("zendesk.configured")}>
                <Flag on={status.data.zendesk.configured} yes={yes} no={no} />
              </Row>
              <Row label={t("zendesk.source")}>{status.data.zendesk.source_type}</Row>
              <Row label={t("zendesk.lastWebhook")}>
                {status.data.zendesk.last_webhook_at
                  ? `${formatDateTime(status.data.zendesk.last_webhook_at)} (${formatRelative(status.data.zendesk.last_webhook_at)})`
                  : t("never")}
              </Row>
            </Card>
            <Card title={t("slack.title")} footer={<CheckNow name="slack" />}>
              <Row label={t("slack.configured")}>
                <Flag on={status.data.slack.configured} yes={yes} no={no} />
              </Row>
              <Row label={t("slack.notifier")}>{status.data.slack.notifier_type}</Row>
              <Row label={t("slack.channels")}>{status.data.slack.channels.join(", ") || "–"}</Row>
            </Card>
            <LlmCard llm={status.data.llm} />
            <Card title={t("worker.title")}>
              <Row label={t("worker.database")}>
                <Flag on={status.data.database_ok} yes={t("ok")} no={t("down")} />
              </Row>
              <Row label={t("worker.pending")}>{status.data.worker.pending}</Row>
              <Row label={t("worker.oldestPending")}>
                {formatRelative(status.data.worker.oldest_pending_at)}
              </Row>
              <Row label={t("worker.lastProcessed")}>
                {status.data.worker.last_processed_at
                  ? formatRelative(status.data.worker.last_processed_at)
                  : t("never")}
              </Row>
            </Card>
          </div>
          <section className="card mt-4 p-4">
            <h2 className="mb-1 text-base font-semibold">{t("secrets.title")}</h2>
            <p className="mb-2 text-sm text-muted">{t("secrets.help")}</p>
            <dl className="grid gap-x-6 sm:grid-cols-2">
              {Object.entries(status.data.secrets).map(([name, set]) => (
                <Row key={name} label={name.toUpperCase()}>
                  <Flag on={set} yes={t("secrets.set")} no={t("secrets.missing")} />
                </Row>
              ))}
            </dl>
          </section>
        </>
      )}
    </>
  );
}

function LlmCard({ llm }: { llm: Schemas["LlmStatus"] }) {
  const { t } = useTranslation("integrations");
  return (
    <Card title={t("llm.title")}>
      <Row label={t("llm.provider")}>
        {llm.provider} / {llm.model}
      </Row>
      <Row label={t("llm.window", { hours: llm.window_hours })}>
        {t("llm.calls", { count: llm.calls })}
      </Row>
      <Row label={t("llm.errorRate")}>{formatPercent(llm.error_rate, 1)}</Row>
      <Row label={t("llm.latency")}>
        {llm.avg_latency_ms === null ? "–" : `${formatNumber(llm.avg_latency_ms, 0)} ms`}
      </Row>
      <Row label={t("llm.cost")}>{formatUsd(llm.avg_cost_usd)}</Row>
      <Row label={t("llm.lastSuccess")}>
        {llm.last_success_at ? formatRelative(llm.last_success_at) : t("never")}
      </Row>
    </Card>
  );
}
