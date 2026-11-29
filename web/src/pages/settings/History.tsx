import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { api, unwrap, type Schemas } from "@/api/client";
import { ConfirmDialog } from "@/components/ConfirmDialog";
import { Empty, ErrorState, Loading } from "@/components/States";
import { formatDateTime } from "@/lib/format";

type Entry = Schemas["HistoryEntry"];

// "settings.mode" -> "mode"; the old plain "settings" counts as an update.
const actionKey = (action: string) => action.replace(/^settings\.?/, "") || "update";

/** Past settings changes, newest first, each with an undo. */
export function History({ version, mode }: { version: number; mode: string }) {
  const { t } = useTranslation("settings");
  const client = useQueryClient();
  const [pending, setPending] = useState<Entry | null>(null);

  const history = useQuery({
    queryKey: ["settings", "history"],
    queryFn: () => unwrap(api.GET("/api/v1/settings/history", { params: { query: { limit: 50 } } })),
  });

  // Undoing can bring live mode back; that needs the same typed confirmation.
  const goesLive = pending !== null && pending.before?.mode === "live" && mode !== "live";

  const undo = useMutation({
    mutationFn: (entry: Entry) =>
      unwrap(
        api.POST("/api/v1/settings/history/{entry_id}/undo", {
          params: { path: { entry_id: entry.id } },
          body: { version, confirm: entry.before?.mode === "live" ? "live" : null },
        }),
      ),
    onSuccess: async () => {
      setPending(null);
      await Promise.all([
        client.invalidateQueries({ queryKey: ["settings"] }),
        client.invalidateQueries({ queryKey: ["me"] }),
      ]);
    },
  });

  const close = () => {
    undo.reset();
    setPending(null);
  };

  return (
    <section className="card p-4" aria-labelledby="history-title">
      <h2 id="history-title" className="text-base font-semibold">
        {t("history.title")}
      </h2>
      {history.isPending ? <Loading /> : null}
      {history.isError ? <ErrorState error={history.error} onRetry={() => void history.refetch()} /> : null}
      {history.data && history.data.items.length === 0 ? <Empty>{t("history.empty")}</Empty> : null}
      {history.data && history.data.items.length > 0 ? (
        <ul className="mt-3 divide-y divide-border">
          {history.data.items.map((entry) => (
            <li key={entry.id} className="flex flex-wrap items-center justify-between gap-2 py-2 text-sm">
              <div>
                <p className="font-medium">
                  {t(`history.actions.${actionKey(entry.action)}`, { defaultValue: entry.action })}
                  {entry.changed.length > 0 ? (
                    <span className="ml-2 font-normal text-muted">
                      {entry.changed.map((key) => t(`history.keys.${key}`, { defaultValue: key })).join(", ")}
                    </span>
                  ) : null}
                </p>
                <p className="text-xs text-muted">
                  {entry.actor} · {formatDateTime(entry.created_at)}
                </p>
              </div>
              <button type="button" className="btn" onClick={() => setPending(entry)}>
                {t("history.undo")}
              </button>
            </li>
          ))}
        </ul>
      ) : null}
      <ConfirmDialog
        open={pending !== null}
        title={t("history.undoTitle")}
        confirmLabel={t("history.undo")}
        typeToConfirm={goesLive ? "live" : undefined}
        danger={goesLive}
        busy={undo.isPending}
        onConfirm={() => pending && undo.mutate(pending)}
        onCancel={close}
      >
        <p>{t("history.undoBody")}</p>
        {goesLive ? <p className="mt-2">{t("history.undoLive")}</p> : null}
        {undo.isError ? (
          <p role="alert" className="mt-2 text-danger">
            {undo.error.message}
          </p>
        ) : null}
      </ConfirmDialog>
    </section>
  );
}
