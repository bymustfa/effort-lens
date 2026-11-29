import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";

import { ApiError, api, unwrap, type Schemas } from "@/api/client";
import { PageHeader } from "@/components/PageHeader";
import { Empty, ErrorState, Loading } from "@/components/States";
import { formatDateTime, formatPercent } from "@/lib/format";

type Effort = Schemas["LabelIn"]["effort"];
type Category = Schemas["Category"];
type Impact = Schemas["BusinessImpact"];
type Sample = "auto" | "random" | "uncertain" | "borderline" | "corrected";

const SAMPLES: Sample[] = ["auto", "uncertain", "borderline", "corrected", "random"];
const EFFORTS: Effort[] = ["low", "medium", "high"];
const CATEGORIES: Category[] = ["billing", "hardware", "onboarding", "software", "other"];
const IMPACTS: Impact[] = ["none", "degraded", "blocked"];

function isTextField(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  if (target instanceof HTMLTextAreaElement || target instanceof HTMLSelectElement) return true;
  return target instanceof HTMLInputElement && target.type !== "radio" && target.type !== "checkbox";
}

function Progress() {
  const { t } = useTranslation("labeling");
  const progress = useQuery({
    queryKey: ["labeling", "progress"],
    queryFn: () => unwrap(api.GET("/api/v1/labeling/progress")),
  });
  if (progress.isError) return <ErrorState error={progress.error} onRetry={() => void progress.refetch()} />;
  if (!progress.data) return null;
  const p = progress.data;
  const a = p.agreement;
  const share = p.target > 0 ? Math.min(1, p.labeled_tickets / p.target) : 0;
  return (
    <section aria-label={t("progress.title")} className="card mb-6 p-4">
      <div className="flex flex-wrap items-baseline justify-between gap-2 text-sm">
        <span className="font-medium">
          {t("progress.total")}: {t("progress.target", { done: p.labeled_tickets, target: p.target })}
        </span>
        <span className="text-muted">
          {t("progress.mine")}: <span className="tabular-nums">{p.labeled_by_me}</span>
        </span>
      </div>
      <div
        role="progressbar"
        aria-valuemin={0}
        aria-valuemax={p.target}
        aria-valuenow={p.labeled_tickets}
        aria-label={t("progress.total")}
        className="mt-2 h-2 overflow-hidden rounded bg-surface-2"
      >
        <div className="h-full bg-accent" style={{ width: `${share * 100}%` }} />
      </div>
      <dl className="mt-3 grid gap-3 text-sm sm:grid-cols-2">
        <div>
          <dt className="text-xs text-muted">{t("progress.labelerAgreement")}</dt>
          <dd className="text-lg font-semibold tabular-nums">
            {a.labeler_agreement === null ? t("progress.none") : formatPercent(a.labeler_agreement)}
          </dd>
          <dd className="text-xs text-muted">
            {t("progress.labelerAgreementHelp", { count: a.shared_tickets })}
          </dd>
        </div>
        <div>
          <dt className="text-xs text-muted">{t("progress.modelAgreement")}</dt>
          <dd className="text-lg font-semibold tabular-nums">
            {a.model_agreement === null ? t("progress.none") : formatPercent(a.model_agreement)}
          </dd>
          <dd className="text-xs text-muted">
            {t("progress.modelAgreementHelp", { count: a.compared_with_model })}
          </dd>
        </div>
      </dl>
    </section>
  );
}

function TicketPane({ ticket, remaining }: { ticket: Schemas["MaskedTicket"]; remaining: number }) {
  const { t } = useTranslation("labeling");
  return (
    <section aria-label={t("ticket.title")} className="card p-4">
      <header className="border-b border-border pb-3">
        <p className="text-xs text-muted">
          #{ticket.ticket_id} · {t("ticket.remaining", { count: remaining })}
        </p>
        <h2 className="mt-1 text-lg font-semibold">{ticket.subject}</h2>
        <p className="mt-1 text-xs text-muted">{t("ticket.masked")}</p>
      </header>
      <ol className="mt-3 max-h-[60vh] space-y-3 overflow-y-auto">
        {ticket.comments.map((comment) => (
          <li
            key={comment.id}
            className={`rounded-md border border-border p-3 text-sm ${
              comment.author_role === "customer" ? "bg-surface" : "bg-surface-2"
            }`}
          >
            <p className="flex flex-wrap justify-between gap-2 text-xs text-muted">
              <span>
                {t(`ticket.${comment.author_role}`, { defaultValue: comment.author_role })}
                {comment.public ? "" : ` · ${t("ticket.private")}`}
              </span>
              <span>{formatDateTime(comment.created_at)}</span>
            </p>
            <p className="mt-1 whitespace-pre-wrap">{comment.body}</p>
          </li>
        ))}
      </ol>
    </section>
  );
}

function LabelForm({
  ticketId,
  decisionId,
  busy,
  error,
  onSave,
  onSkip,
}: {
  ticketId: string;
  decisionId: number | null;
  busy: boolean;
  error: unknown;
  onSave: (body: Schemas["LabelIn"]) => void;
  onSkip: () => void;
}) {
  const { t } = useTranslation("labeling");
  const [effort, setEffort] = useState<Effort | null>(null);
  const [score, setScore] = useState("");
  const [category, setCategory] = useState<Category | "">("");
  const [impact, setImpact] = useState<Impact | "">("");
  const [missing, setMissing] = useState(false);

  const save = useCallback(() => {
    if (busy) return;
    if (effort === null) {
      setMissing(true);
      return;
    }
    onSave({
      ticket_id: ticketId,
      effort,
      score: score === "" ? null : Number(score),
      category: category || null,
      business_impact: impact || null,
      decision_id: decisionId,
    });
  }, [busy, effort, score, category, impact, ticketId, decisionId, onSave]);

  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      if (event.ctrlKey || event.metaKey || event.altKey) return;
      if (isTextField(event.target)) return;
      if (event.key === "1" || event.key === "2" || event.key === "3") {
        setEffort(EFFORTS[Number(event.key) - 1] ?? null);
        setMissing(false);
      } else if (event.key === "s" || event.key === "S") {
        if (event.target instanceof HTMLButtonElement) return;
        onSkip();
      } else if (event.key === "Enter") {
        // A focused button keeps its own Enter behaviour.
        if (event.target instanceof HTMLButtonElement) return;
        event.preventDefault();
        save();
      }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [save, onSkip]);

  return (
    <form
      className="card p-4"
      onSubmit={(event) => {
        event.preventDefault();
        save();
      }}
    >
      <fieldset>
        <legend className="text-sm font-medium">{t("form.effort")}</legend>
        <div className="mt-2 grid grid-cols-3 gap-2">
          {EFFORTS.map((value, index) => (
            <label
              key={value}
              className={`btn cursor-pointer justify-center ${
                effort === value ? "border-accent bg-accent/10 text-accent" : ""
              }`}
            >
              <input
                type="radio"
                name="effort"
                value={value}
                checked={effort === value}
                onChange={() => {
                  setEffort(value);
                  setMissing(false);
                }}
                className="sr-only"
              />
              <kbd className="rounded bg-surface-2 px-1 text-xs text-muted">{index + 1}</kbd>
              {t(`form.${value}`)}
            </label>
          ))}
        </div>
        {missing ? (
          <p role="alert" className="mt-2 text-sm text-danger">
            {t("form.noEffort")}
          </p>
        ) : null}
      </fieldset>

      <div className="mt-4 grid gap-3 sm:grid-cols-3">
        <label className="block text-sm">
          {t("form.score")}
          <input
            className="input mt-1 w-full"
            type="number"
            min={1}
            max={7}
            step={0.5}
            value={score}
            onChange={(event) => setScore(event.target.value)}
          />
        </label>
        <label className="block text-sm">
          {t("form.category")}
          <select
            className="input mt-1 w-full"
            value={category}
            onChange={(event) => setCategory(event.target.value as Category | "")}
          >
            <option value="">{t("form.unset")}</option>
            {CATEGORIES.map((value) => (
              <option key={value} value={value}>
                {t(`categories.${value}`)}
              </option>
            ))}
          </select>
        </label>
        <label className="block text-sm">
          {t("form.impact")}
          <select
            className="input mt-1 w-full"
            value={impact}
            onChange={(event) => setImpact(event.target.value as Impact | "")}
          >
            <option value="">{t("form.unset")}</option>
            {IMPACTS.map((value) => (
              <option key={value} value={value}>
                {t(`impacts.${value}`)}
              </option>
            ))}
          </select>
        </label>
      </div>

      {error ? (
        <div className="mt-3">
          <ErrorState error={error} />
        </div>
      ) : null}

      <div className="mt-4 flex flex-wrap items-center justify-between gap-3">
        <p className="text-xs text-muted" aria-label={t("shortcuts.title")}>
          <kbd className="rounded bg-surface-2 px-1">1</kbd>
          <kbd className="ml-0.5 rounded bg-surface-2 px-1">2</kbd>
          <kbd className="ml-0.5 rounded bg-surface-2 px-1">3</kbd> {t("shortcuts.effort")} ·{" "}
          {t("shortcuts.skip")} · {t("shortcuts.save")}
        </p>
        <div className="flex gap-2">
          <button type="button" className="btn" onClick={onSkip} disabled={busy}>
            {t("form.skip")}
          </button>
          <button type="submit" className="btn btn-primary" disabled={busy}>
            {t("form.save")}
          </button>
        </div>
      </div>
    </form>
  );
}

export default function Page() {
  const { t } = useTranslation("labeling");
  const client = useQueryClient();
  const [sample, setSample] = useState<Sample>("auto");
  const [skipped, setSkipped] = useState<string[]>([]);
  const [notice, setNotice] = useState<string | null>(null);

  const next = useQuery({
    queryKey: ["labeling", "next", sample, skipped],
    queryFn: () =>
      unwrap(api.GET("/api/v1/labeling/next", { params: { query: { sample, exclude: skipped } } })),
    // The ticket must not change under the labeler's hands.
    staleTime: Infinity,
    refetchOnWindowFocus: false,
    retry: false,
  });

  const save = useMutation({
    mutationFn: (body: Schemas["LabelIn"]) => unwrap(api.POST("/api/v1/labeling/labels", { body })),
    onSuccess: () => {
      setNotice(t("form.saved"));
      void client.invalidateQueries({ queryKey: ["labeling"] });
    },
  });

  const data = next.data;
  const ticketId = data?.ticket?.ticket_id;
  const skip = useCallback(() => {
    if (ticketId) setSkipped((ids) => [...ids, ticketId]);
    setNotice(null);
    save.reset();
  }, [ticketId, save]);

  function body() {
    if (next.isPending) return <Loading />;
    if (next.isError) {
      if (next.error instanceof ApiError && next.error.status === 503) {
        return <Empty>{t("noSource")}</Empty>;
      }
      return <ErrorState error={next.error} onRetry={() => void next.refetch()} />;
    }
    if (!data?.ticket) {
      return (
        <div className="card p-6 text-center text-sm text-muted">
          <p>{skipped.length > 0 ? t("doneSkipped") : t("done")}</p>
          {skipped.length > 0 ? (
            <button type="button" className="btn mt-3" onClick={() => setSkipped([])}>
              {t("showSkipped")}
            </button>
          ) : null}
        </div>
      );
    }
    return (
      <div className="grid gap-4 lg:grid-cols-2">
        <TicketPane ticket={data.ticket} remaining={data.remaining} />
        <LabelForm
          key={data.ticket.ticket_id}
          ticketId={data.ticket.ticket_id}
          decisionId={data.decision_id}
          busy={save.isPending}
          error={save.error}
          onSave={(label) => save.mutate(label)}
          onSkip={skip}
        />
      </div>
    );
  }

  return (
    <>
      <PageHeader
        title={t("title")}
        subtitle={t("subtitle")}
        actions={
          <label className="flex items-center gap-2 text-sm">
            {t("sample.label")}
            <select
              className="input"
              value={sample}
              onChange={(event) => {
                setSample(event.target.value as Sample);
                setSkipped([]);
                setNotice(null);
              }}
            >
              {SAMPLES.map((value) => (
                <option key={value} value={value}>
                  {t(`sample.${value}`)}
                </option>
              ))}
            </select>
          </label>
        }
      />
      <Progress />
      {notice ? (
        <p role="status" className="mb-3 text-sm text-success">
          {notice}
        </p>
      ) : null}
      {body()}
    </>
  );
}
