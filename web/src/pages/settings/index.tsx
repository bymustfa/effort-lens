import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { api, ApiError, unwrap, type Schemas } from "@/api/client";
import { PageHeader } from "@/components/PageHeader";
import { ErrorState, Loading } from "@/components/States";

import { History } from "./History";
import { ModeConfirm } from "./ModeConfirm";
import { ReadOnly } from "./ReadOnly";
import { RulesForm, type Draft } from "./RulesForm";
import { Simulation } from "./Simulation";

const MODES = ["dry-run", "shadow", "live"] as const;
const WINDOWS = [7, 30, 90] as const;

type Settings = Schemas["SettingsOut"];

function toDraft(settings: Settings): Draft {
  return structuredClone({
    weights: settings.effective.weights,
    escalation: settings.effective.escalation,
  });
}

function sameDraft(a: Draft, b: Draft): boolean {
  return JSON.stringify(a) === JSON.stringify(b);
}

function ModeSection({ settings }: { settings: Settings }) {
  const { t } = useTranslation("settings");
  const common = useTranslation();
  const client = useQueryClient();
  const [confirmLive, setConfirmLive] = useState(false);
  const current = settings.effective.mode;

  const change = useMutation({
    mutationFn: (mode: (typeof MODES)[number]) =>
      unwrap(api.PUT("/api/v1/settings/mode", { body: { version: settings.version, mode } })),
    onSuccess: async () => {
      await Promise.all([
        client.invalidateQueries({ queryKey: ["settings"] }),
        client.invalidateQueries({ queryKey: ["me"] }),
      ]);
    },
  });

  return (
    <section className="card p-4" aria-labelledby="mode-title">
      <h2 id="mode-title" className="text-base font-semibold">
        {t("mode.title")}
      </h2>
      <p className="mt-1 text-sm text-muted">{t("mode.help")}</p>
      <div role="radiogroup" aria-labelledby="mode-title" className="mt-3 grid gap-3 sm:grid-cols-3">
        {MODES.map((mode) => (
          <button
            key={mode}
            type="button"
            role="radio"
            aria-checked={mode === current}
            disabled={change.isPending}
            className={`card p-3 text-left ${mode === current ? "border-accent ring-1 ring-accent" : ""}`}
            onClick={() => {
              if (mode === current) return;
              if (mode === "live") setConfirmLive(true);
              else change.mutate(mode);
            }}
          >
            <span className="block font-medium">{common.t(`mode.${mode}.label`)}</span>
            <span className="mt-1 block text-xs text-muted">{common.t(`mode.${mode}.help`)}</span>
          </button>
        ))}
      </div>
      {change.isError ? (
        <p role="alert" className="mt-2 text-sm text-danger">
          {change.error.message}
        </p>
      ) : null}
      <ModeConfirm open={confirmLive} version={settings.version} onClose={() => setConfirmLive(false)} />
    </section>
  );
}

function RulesEditor({ settings, onSaved }: { settings: Settings; onSaved: () => void }) {
  const { t } = useTranslation("settings");
  const common = useTranslation();
  const client = useQueryClient();
  const saved = toDraft(settings);
  const [draft, setDraft] = useState<Draft>(saved);
  const [days, setDays] = useState<(typeof WINDOWS)[number]>(30);
  const dirty = !sameDraft(draft, saved);

  const simulate = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST("/api/v1/settings/simulate", {
          body: { weights: draft.weights, escalation: draft.escalation, days },
        }),
      ),
  });

  const save = useMutation({
    mutationFn: () =>
      unwrap(
        api.PUT("/api/v1/settings", {
          body: { version: settings.version, weights: draft.weights, escalation: draft.escalation },
        }),
      ),
    onSuccess: async () => {
      simulate.reset();
      onSaved();
      await client.invalidateQueries({ queryKey: ["settings"] });
    },
  });

  const conflict = save.error instanceof ApiError && save.error.status === 409;

  return (
    <>
      <RulesForm
        draft={draft}
        onChange={(next) => {
          setDraft(next);
          simulate.reset();
        }}
      />
      <div className="card flex flex-wrap items-end gap-3 p-4">
        <label className="flex flex-col gap-1 text-sm">
          {t("simulation.windowLabel")}
          <select
            className="input"
            value={days}
            onChange={(event) => setDays(Number(event.target.value) as (typeof WINDOWS)[number])}
          >
            {WINDOWS.map((value) => (
              <option key={value} value={value}>
                {t("simulation.windowOption", { days: value })}
              </option>
            ))}
          </select>
        </label>
        <button
          type="button"
          className="btn"
          disabled={simulate.isPending}
          onClick={() => simulate.mutate()}
        >
          {simulate.isPending ? t("simulation.running") : t("simulation.run")}
        </button>
        <button
          type="button"
          className="btn btn-primary"
          disabled={!dirty || save.isPending}
          onClick={() => save.mutate()}
        >
          {common.t("actions.save")}
        </button>
        <button
          type="button"
          className="btn"
          disabled={!dirty}
          onClick={() => {
            setDraft(saved);
            simulate.reset();
          }}
        >
          {t("reset")}
        </button>
        {dirty && !simulate.data ? <p className="text-xs text-muted">{t("simulation.hint")}</p> : null}
      </div>
      {save.isError ? (
        <div role="alert" className="card border-danger/40 p-3 text-sm text-danger">
          {conflict ? t("conflict") : save.error.message}
          {conflict ? (
            <button
              type="button"
              className="btn ml-3"
              onClick={() => void client.invalidateQueries({ queryKey: ["settings"] })}
            >
              {t("reload")}
            </button>
          ) : null}
        </div>
      ) : null}
      {simulate.isError ? <ErrorState error={simulate.error} onRetry={() => simulate.mutate()} /> : null}
      {simulate.data ? <Simulation result={simulate.data} /> : null}
    </>
  );
}

export default function Page() {
  const { t } = useTranslation("settings");
  const [saved, setSaved] = useState(false);
  const settings = useQuery({
    queryKey: ["settings"],
    queryFn: () => unwrap(api.GET("/api/v1/settings")),
  });

  return (
    <div className="flex flex-col gap-6">
      <PageHeader title={t("title")} subtitle={t("subtitle")} />
      {settings.isPending ? <Loading /> : null}
      {settings.isError ? (
        <ErrorState error={settings.error} onRetry={() => void settings.refetch()} />
      ) : null}
      {settings.data ? (
        <>
          <ModeSection settings={settings.data} />
          {/* Remount when a new version arrives so the draft restarts from what is saved. */}
          <RulesEditor key={settings.data.version} settings={settings.data} onSaved={() => setSaved(true)} />
          {saved ? (
            <p role="status" className="text-sm text-success">
              {t("saved")}
            </p>
          ) : null}
          <History version={settings.data.version} mode={settings.data.effective.mode} />
          <ReadOnly settings={settings.data.readonly} />
        </>
      ) : null}
    </div>
  );
}
