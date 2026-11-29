// Owned by area B (human input): correction form and rescore button for one decision.
// Area A renders it on the decision detail page.
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";

import { api, unwrap, type Schemas } from "@/api/client";
import { useMe } from "@/auth";
import { ConfirmDialog } from "@/components/ConfirmDialog";
import { ErrorState } from "@/components/States";
import { hasRole } from "@/lib/roles";

const CATEGORIES = ["billing", "hardware", "onboarding", "software", "other"] as const;
const IMPACTS = ["none", "degraded", "blocked"] as const;

export interface DecisionActionsProps {
  decision: Pick<Schemas["DecisionSummary"], "id" | "ticket_id" | "uncertain">;
}

export function DecisionActions({ decision }: DecisionActionsProps) {
  const { t } = useTranslation("corrections");
  const client = useQueryClient();
  const me = useMe();
  const [score, setScore] = useState("");
  const [category, setCategory] = useState("");
  const [impact, setImpact] = useState("");
  const [note, setNote] = useState("");
  const [asking, setAsking] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);

  const refresh = () => {
    for (const key of ["decisions", "decision", "uncertain", "corrections"]) {
      void client.invalidateQueries({ queryKey: [key] });
    }
  };

  const correct = useMutation({
    mutationFn: (body: Schemas["CorrectionIn"]) =>
      unwrap(
        api.POST("/api/v1/corrections/decisions/{decision_id}", {
          params: { path: { decision_id: decision.id } },
          body,
        }),
      ),
    onSuccess: (_, body) => {
      setNotice(body.confirm ? t("form.confirmed") : t("form.saved"));
      setAsking(false);
      setScore("");
      setNote("");
      refresh();
    },
    onError: () => setAsking(false),
  });
  const rescore = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST("/api/v1/corrections/tickets/{ticket_id}/rescore", {
          params: { path: { ticket_id: decision.ticket_id } },
        }),
      ),
    onSuccess: () => {
      setNotice(t("form.rescoreQueued"));
      refresh();
    },
  });

  if (!hasRole(me.data?.user.role, "lead")) return null;

  const parsed = Number(score);
  const validScore = score !== "" && Number.isFinite(parsed) && parsed >= 1 && parsed <= 7;
  const busy = correct.isPending || rescore.isPending;
  const error = correct.error ?? rescore.error;

  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (validScore) setAsking(true);
  };
  const save = () =>
    correct.mutate({
      score: parsed,
      confirm: false,
      note: note.trim() || undefined,
      category: (category || undefined) as Schemas["CorrectionIn"]["category"],
      business_impact: (impact || undefined) as Schemas["CorrectionIn"]["business_impact"],
    });

  return (
    <section className="card p-4" data-decision-actions={decision.id}>
      <h2 className="text-base font-semibold">{t("form.title")}</h2>
      <form className="mt-3 grid gap-3 sm:grid-cols-2" onSubmit={submit}>
        <label className="text-sm">
          {t("form.score")}
          <input
            className="input mt-1 w-full"
            type="number"
            min={1}
            max={7}
            step={0.1}
            value={score}
            onChange={(event) => setScore(event.target.value)}
          />
        </label>
        <label className="text-sm">
          {t("form.category")}
          <select
            className="input mt-1 w-full"
            value={category}
            onChange={(event) => setCategory(event.target.value)}
          >
            <option value="">{t("form.keep")}</option>
            {CATEGORIES.map((value) => (
              <option key={value} value={value}>
                {t(`category.${value}`)}
              </option>
            ))}
          </select>
        </label>
        <label className="text-sm">
          {t("form.impact")}
          <select
            className="input mt-1 w-full"
            value={impact}
            onChange={(event) => setImpact(event.target.value)}
          >
            <option value="">{t("form.keep")}</option>
            {IMPACTS.map((value) => (
              <option key={value} value={value}>
                {t(`impact.${value}`)}
              </option>
            ))}
          </select>
        </label>
        <label className="text-sm sm:col-span-2">
          {t("form.note")}
          <textarea
            className="input mt-1 w-full"
            rows={2}
            maxLength={2000}
            value={note}
            onChange={(event) => setNote(event.target.value)}
          />
        </label>
        <div className="flex flex-wrap gap-2 sm:col-span-2">
          <button type="submit" className="btn btn-primary" disabled={busy || !validScore}>
            {t("form.save")}
          </button>
          <button
            type="button"
            className="btn"
            disabled={busy}
            onClick={() => correct.mutate({ confirm: true, note: note.trim() || undefined })}
          >
            {t("form.confirmScore")}
          </button>
          <button type="button" className="btn" disabled={busy} onClick={() => rescore.mutate()}>
            {t("form.rescore")}
          </button>
        </div>
      </form>
      {notice && !error ? (
        <p role="status" className="mt-3 text-sm text-success">
          {notice}
        </p>
      ) : null}
      {error ? (
        <div className="mt-3">
          <ErrorState error={error} />
        </div>
      ) : null}
      <ConfirmDialog
        open={asking}
        title={t("form.confirmTitle")}
        confirmLabel={t("form.save")}
        busy={correct.isPending}
        onCancel={() => setAsking(false)}
        onConfirm={save}
      >
        {t("form.confirmBody", { score: validScore ? parsed : "", ticket: decision.ticket_id })}
      </ConfirmDialog>
    </section>
  );
}
