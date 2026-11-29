import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { api, unwrap, type Schemas } from "@/api/client";
import { ConfirmDialog } from "@/components/ConfirmDialog";
import { ErrorState, Loading } from "@/components/States";
import { formatUsd } from "@/lib/format";

type Body = Schemas["EvalRunIn"];

export function NewRun() {
  const { t } = useTranslation("eval");
  const client = useQueryClient();
  const options = useQuery({
    queryKey: ["eval", "options"],
    queryFn: () => unwrap(api.GET("/api/v1/eval/options")),
  });
  const [dataset, setDataset] = useState<Body["dataset"]>("demo");
  const [provider, setProvider] = useState<string | null>(null);
  const [model, setModel] = useState<string | null>(null);
  const [prompt, setPrompt] = useState<string | null>(null);
  const [runs, setRuns] = useState("1");
  const [limit, setLimit] = useState("");
  const [estimate, setEstimate] = useState<Schemas["CostEstimate"] | null>(null);
  const [confirming, setConfirming] = useState(false);
  const [startedId, setStartedId] = useState<number | null>(null);

  const run = useMutation({
    mutationFn: (dry: boolean) => {
      const body = {
        dataset,
        provider: (provider ?? options.data?.default_provider) as Body["provider"],
        model: model ?? options.data?.default_model,
        prompt_version: prompt ?? options.data?.default_prompt_version,
        runs: Number(runs) || 1,
        limit: limit === "" ? null : Number(limit),
        dry,
      } satisfies Body;
      return unwrap(api.POST("/api/v1/eval/runs", { body }));
    },
    onSuccess: (data) => {
      setEstimate(data.estimate);
      if (!data.dry) {
        setConfirming(false);
        setStartedId(data.run?.id ?? null);
        void client.invalidateQueries({ queryKey: ["eval", "runs"] });
      }
    },
  });

  // Any change to the form makes the shown estimate stale.
  function edit<T>(set: (value: T) => void) {
    return (value: T) => {
      set(value);
      setEstimate(null);
      setStartedId(null);
    };
  }

  if (options.isPending) return <Loading />;
  if (options.isError) return <ErrorState error={options.error} onRetry={() => void options.refetch()} />;
  const o = options.data;

  return (
    <section className="card mt-6 p-4" aria-label={t("new.title")}>
      <h2 className="text-base font-semibold">{t("new.title")}</h2>
      <form
        className="mt-3 grid gap-3 sm:grid-cols-3"
        onSubmit={(event) => {
          event.preventDefault();
          run.mutate(true);
        }}
      >
        <label className="block text-sm">
          {t("new.dataset")}
          <select
            className="input mt-1 w-full"
            value={dataset}
            onChange={(e) => edit(setDataset)(e.target.value as Body["dataset"])}
          >
            {o.datasets.map((d) => (
              <option key={d.id} value={d.id}>
                {t("new.datasetTickets", { name: t(`datasets.${d.id as "demo" | "gold"}`), count: d.tickets })}
              </option>
            ))}
          </select>
        </label>
        <label className="block text-sm">
          {t("new.provider")}
          <select
            className="input mt-1 w-full"
            value={provider ?? o.default_provider}
            onChange={(e) => edit(setProvider)(e.target.value)}
          >
            {o.providers.map((p) => (
              <option key={p} value={p}>
                {p}
              </option>
            ))}
          </select>
        </label>
        <label className="block text-sm">
          {t("new.model")}
          <input
            className="input mt-1 w-full"
            value={model ?? o.default_model}
            onChange={(e) => edit(setModel)(e.target.value)}
          />
        </label>
        <label className="block text-sm">
          {t("new.prompt")}
          <input
            className="input mt-1 w-full"
            value={prompt ?? o.default_prompt_version}
            onChange={(e) => edit(setPrompt)(e.target.value)}
          />
        </label>
        <label className="block text-sm">
          {t("new.runs")}
          <input
            className="input mt-1 w-full"
            type="number"
            min={1}
            max={5}
            value={runs}
            onChange={(e) => edit(setRuns)(e.target.value)}
          />
        </label>
        <label className="block text-sm">
          {t("new.limit")}
          <input
            className="input mt-1 w-full"
            type="number"
            min={1}
            value={limit}
            onChange={(e) => edit(setLimit)(e.target.value)}
          />
        </label>
        <div className="flex gap-2 sm:col-span-3">
          <button type="submit" className="btn" disabled={run.isPending}>
            {run.isPending && run.variables ? t("new.estimating") : t("new.estimate")}
          </button>
          <button
            type="button"
            className="btn btn-primary"
            disabled={run.isPending || estimate === null}
            onClick={() => setConfirming(true)}
          >
            {t("new.start")}
          </button>
        </div>
      </form>

      {run.isError ? (
        <div className="mt-3">
          <ErrorState error={run.error} />
        </div>
      ) : null}
      {estimate ? (
        <div className="mt-3 text-sm" role="status">
          <p>{t("new.estimateLine", { tickets: estimate.tickets, runs: estimate.runs, calls: estimate.calls })}</p>
          <p className="text-muted">
            {estimate.total_usd === null
              ? t("new.estimateUnknown")
              : t("new.estimateCost", {
                  total: formatUsd(estimate.total_usd),
                  unit: formatUsd(estimate.unit_cost_usd),
                  count: estimate.sample_size,
                })}
          </p>
        </div>
      ) : null}
      {startedId !== null ? (
        <p role="status" className="mt-3 text-sm text-success">
          {t("new.started", { id: startedId })}
        </p>
      ) : null}

      <ConfirmDialog
        open={confirming}
        title={t("new.confirmTitle")}
        confirmLabel={t("new.confirm")}
        danger
        busy={run.isPending}
        onConfirm={() => run.mutate(false)}
        onCancel={() => setConfirming(false)}
      >
        <p>{t("new.confirmBody", { calls: estimate?.calls ?? 0 })}</p>
        <p className="mt-1 font-medium">
          {estimate?.total_usd == null
            ? t("new.confirmUnknown")
            : t("new.confirmCost", { total: formatUsd(estimate.total_usd) })}
        </p>
      </ConfirmDialog>
    </section>
  );
}
