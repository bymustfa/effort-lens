import { useTranslation } from "react-i18next";

const TONE: Record<string, string> = {
  "dry-run": "bg-surface-2 text-muted",
  shadow: "bg-warning/15 text-warning",
  live: "bg-danger/15 text-danger",
};

/** Always visible: what the system does with a high score right now. */
export function ModeBadge({ mode }: { mode: string }) {
  const { t } = useTranslation();
  return (
    <span
      className={`badge font-semibold uppercase ${TONE[mode] ?? TONE["dry-run"]}`}
      title={t(`mode.${mode}.help`, { defaultValue: "" })}
      data-testid="mode-badge"
    >
      {t(`mode.${mode}.label`, { defaultValue: mode })}
    </span>
  );
}
