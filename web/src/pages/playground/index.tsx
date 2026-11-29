import { useMutation } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";

import { ApiError, api, unwrap, type Schemas } from "@/api/client";
import { PageHeader } from "@/components/PageHeader";
import { ScoreBadge } from "@/components/ScoreBadge";
import { formatNumber, formatUsd } from "@/lib/format";

type Result = Schemas["PlaygroundResult"];
type Body = Schemas["PlaygroundRequest"];

/** The request body for what the user typed, or null when the pasted text is not a JSON object. */
function toBody(mode: "id" | "paste", ticketId: string, pasted: string): Body | null {
  if (mode === "id") return ticketId.trim() ? { ticket_id: ticketId.trim() } : null;
  try {
    const ticket: unknown = JSON.parse(pasted);
    return ticket && typeof ticket === "object" ? { ticket: ticket as Body["ticket"] } : null;
  } catch {
    return null;
  }
}

export default function Page() {
  const { t } = useTranslation("playground");
  const [mode, setMode] = useState<"id" | "paste">("id");
  const [ticketId, setTicketId] = useState("");
  const [pasted, setPasted] = useState("");
  const [invalid, setInvalid] = useState(false);

  const run = useMutation({
    mutationFn: (body: Body) => unwrap(api.POST("/api/v1/playground/score", { body })),
  });

  const submit = (event: FormEvent) => {
    event.preventDefault();
    const body = toBody(mode, ticketId, pasted);
    setInvalid(body === null);
    if (body) run.mutate(body);
  };

  const rateLimited = run.error instanceof ApiError && run.error.status === 429;

  return (
    <>
      <PageHeader title={t("title")} subtitle={t("subtitle")} />
      <form onSubmit={submit} className="card mb-6 space-y-3 p-4">
        <fieldset className="flex gap-4 text-sm">
          <legend className="sr-only">{t("form.source")}</legend>
          {(["id", "paste"] as const).map((m) => (
            <label key={m} className="flex items-center gap-2">
              <input type="radio" name="mode" checked={mode === m} onChange={() => setMode(m)} />
              {t(`form.mode.${m}`)}
            </label>
          ))}
        </fieldset>
        {mode === "id" ? (
          <label className="block text-sm">
            {t("form.ticketId")}
            <input
              className="input mt-1 block w-48"
              value={ticketId}
              onChange={(e) => setTicketId(e.target.value)}
            />
          </label>
        ) : (
          <label className="block text-sm">
            {t("form.ticketJson")}
            <textarea
              className="input mt-1 block h-56 w-full font-mono text-xs"
              value={pasted}
              onChange={(e) => setPasted(e.target.value)}
              spellCheck={false}
            />
          </label>
        )}
        <p className="text-xs text-muted">{t("form.note")}</p>
        {invalid ? (
          <p role="alert" className="text-sm text-danger">
            {mode === "id" ? t("form.needId") : t("form.badJson")}
          </p>
        ) : null}
        <button type="submit" className="btn btn-primary" disabled={run.isPending}>
          {run.isPending ? t("form.running") : t("form.run")}
        </button>
      </form>
      {run.isError ? (
        <p role="alert" className="card border-danger/40 p-4 text-sm text-danger">
          {rateLimited ? t("rateLimited") : run.error.message}
        </p>
      ) : null}
      {run.data ? <Outcome result={run.data} /> : null}
    </>
  );
}

function Outcome({ result }: { result: Result }) {
  const { t } = useTranslation("playground");
  const labels = result.labels;
  return (
    <section aria-label={t("result.title")} className="grid gap-4 md:grid-cols-2">
      <div className="card p-4">
        <h2 className="mb-2 text-base font-semibold">{t("result.score")}</h2>
        <p className="flex items-center gap-3 text-sm">
          <ScoreBadge score={result.score} threshold={result.threshold} />
          <span className="text-muted">{t("result.threshold", { value: formatNumber(result.threshold) })}</span>
          {result.uncertain ? <span className="badge bg-warning/15 text-warning">{t("result.uncertain")}</span> : null}
        </p>
        <p className="mt-2 text-sm">
          {result.would_escalate
            ? t("result.escalates", { channel: result.channel ?? "–" })
            : t("result.noEscalation", { reason: result.escalation_reason })}
        </p>
        <table className="mt-3 w-full text-sm">
          <tbody>
            {Object.entries(result.breakdown).map(([key, points]) => (
              <tr key={key} className={`border-b border-border last:border-0 ${points === 0 ? "text-muted" : ""}`}>
                <th scope="row" className="py-1.5 pr-3 text-left font-normal">
                  {key}
                </th>
                <td className="py-1.5 text-right tabular-nums">
                  {points > 0 ? "+" : ""}
                  {formatNumber(points)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="space-y-4">
        <div className="card p-4">
          <h2 className="mb-2 text-base font-semibold">{t("result.labels")}</h2>
          <dl className="text-sm">
            <Item label={t("result.category")}>{labels.category}</Item>
            <Item label={t("result.impact")}>{labels.business_impact}</Item>
            <Item label={t("result.frustration")}>{labels.frustration}</Item>
            <Item label={t("result.confidence")}>{formatNumber(labels.confidence, 2)}</Item>
            <Item label={t("result.reason")}>{labels.reason}</Item>
          </dl>
        </div>
        <div className="card p-4">
          <h2 className="mb-2 text-base font-semibold">{t("result.cost")}</h2>
          <dl className="text-sm">
            <Item label={t("result.model")}>
              {result.model} ({result.prompt_version})
            </Item>
            <Item label={t("result.costUsd")}>{formatUsd(result.cost_usd)}</Item>
            <Item label={t("result.tokens")}>
              {result.input_tokens ?? "–"} / {result.output_tokens ?? "–"}
            </Item>
            <Item label={t("result.latency")}>
              {result.latency_ms} ms ({t("result.total", { ms: result.total_ms })})
            </Item>
            <Item label={t("result.masked")}>{result.pii_masked ? t("result.yes") : t("result.no")}</Item>
          </dl>
        </div>
      </div>
    </section>
  );
}

function Item({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex justify-between gap-3 py-1">
      <dt className="text-muted">{label}</dt>
      <dd className="text-right">{children}</dd>
    </div>
  );
}
