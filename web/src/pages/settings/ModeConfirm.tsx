import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";

import { api, unwrap } from "@/api/client";
import { ConfirmDialog } from "@/components/ConfirmDialog";

/**
 * Confirms switching to live mode: shows what the last 7 days of shadow
 * decisions would have alerted, and needs the word "live" typed.
 */
export function ModeConfirm({
  open,
  version,
  onClose,
}: {
  open: boolean;
  version: number;
  onClose: () => void;
}) {
  const { t } = useTranslation("settings");
  const client = useQueryClient();

  const preview = useQuery({
    queryKey: ["settings", "live-preview"],
    queryFn: () => unwrap(api.GET("/api/v1/settings/live-preview")),
    enabled: open,
    staleTime: 0,
  });

  const mutation = useMutation({
    mutationFn: () =>
      unwrap(
        api.PUT("/api/v1/settings/mode", { body: { version, mode: "live", confirm: "live" } }),
      ),
    onSuccess: async () => {
      await Promise.all([
        client.invalidateQueries({ queryKey: ["settings"] }),
        client.invalidateQueries({ queryKey: ["me"] }),
      ]);
      onClose();
    },
  });

  const data = preview.data;
  const channels = data ? Object.entries(data.by_channel) : [];

  return (
    <ConfirmDialog
      open={open}
      title={t("live.title")}
      confirmLabel={t("live.confirm")}
      typeToConfirm="live"
      danger
      busy={mutation.isPending}
      onConfirm={() => mutation.mutate()}
      onCancel={() => {
        mutation.reset();
        onClose();
      }}
    >
      <p>{t("live.body")}</p>
      {preview.isPending ? <p className="mt-2">{t("live.loading")}</p> : null}
      {preview.isError ? <p className="mt-2 text-danger">{t("live.previewFailed")}</p> : null}
      {data ? (
        <div className="mt-3" data-testid="live-preview">
          <p className="font-medium text-fg">
            {t("live.summary", {
              alerts: data.would_alert,
              decisions: data.shadow_decisions,
              days: data.days,
            })}
          </p>
          {data.shadow_decisions === 0 ? <p className="mt-1">{t("live.noShadow")}</p> : null}
          {channels.length > 0 ? (
            <ul className="mt-1 list-disc pl-5">
              {channels.map(([channel, count]) => (
                <li key={channel}>
                  {channel}: {count}
                </li>
              ))}
            </ul>
          ) : null}
        </div>
      ) : null}
      {mutation.isError ? (
        <p role="alert" className="mt-2 text-danger">
          {mutation.error.message}
        </p>
      ) : null}
    </ConfirmDialog>
  );
}
