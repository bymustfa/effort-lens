import { useState } from "react";
import { useTranslation } from "react-i18next";

import type { Schemas } from "@/api/client";
import { formatNumber } from "@/lib/format";

export const MIN_THRESHOLD = 3;
export const MAX_THRESHOLD = 7;

/**
 * What-if view over the raw scores: count how many tickets sit at or above a
 * threshold. It never scores anything; the scores come from the server.
 */
export function ThresholdSlider({ distribution }: { distribution: Schemas["ScoreDistribution"] }) {
  const { t } = useTranslation("overview");
  const current = distribution.threshold;
  const [value, setValue] = useState(() => Math.min(MAX_THRESHOLD, Math.max(MIN_THRESHOLD, current)));

  const count = distribution.ces.filter((ces) => ces >= value).length;
  const base = distribution.ces.filter((ces) => ces >= current).length;
  const delta = count - base;
  const avoided = distribution.corrections.filter(
    (c) => c.ces >= current && c.ces < value && c.new_score < current,
  ).length;

  return (
    <section className="card p-4">
      <h2 className="text-base font-semibold">{t("slider.title")}</h2>
      <label className="mt-3 block text-sm">
        {t("slider.label")}: <span className="tabular-nums font-medium">{formatNumber(value)}</span>
        <input
          type="range"
          className="mt-2 block w-full"
          min={MIN_THRESHOLD}
          max={MAX_THRESHOLD}
          step={0.1}
          value={value}
          onChange={(event) => setValue(Number(event.target.value))}
        />
      </label>
      <p className="mt-3 text-lg font-semibold" aria-live="polite">
        {t("slider.wouldAlert", { count })}
      </p>
      <p className="text-sm text-muted">
        {t("slider.perDay", { value: formatNumber(count / Math.max(1, distribution.days)), days: distribution.days })}
      </p>
      <p className="mt-2 text-sm text-muted">{t("slider.current", { threshold: formatNumber(current) })}</p>
      {delta !== 0 ? (
        <p className="text-sm">{t("slider.change", { delta: `${delta > 0 ? "+" : ""}${delta}` })}</p>
      ) : null}
      {avoided > 0 ? <p className="text-sm">{t("slider.avoided", { count: avoided })}</p> : null}
      <p className="mt-3 text-xs text-muted">{t("slider.note")}</p>
    </section>
  );
}
