import { useTranslation } from "react-i18next";

import type { Schemas } from "@/api/client";

/** Settings that only config.yaml changes. */
export function ReadOnly({ settings }: { settings: Schemas["ReadOnlySettings"] }) {
  const { t } = useTranslation("settings");
  const rows: [string, string][] = [
    [t("readonly.llm"), `${settings.llm.provider} / ${settings.llm.model} (${settings.llm.prompt_version})`],
    [t("readonly.source"), settings.source.type],
    [t("readonly.notifier"), settings.notifier.type],
    [t("readonly.maskPii"), settings.mask_pii ? t("readonly.on") : t("readonly.off")],
    [t("readonly.baseUrl"), settings.ui.base_url],
  ];
  return (
    <section className="card p-4" aria-labelledby="readonly-title">
      <h2 id="readonly-title" className="text-base font-semibold">
        {t("readonly.title")}
      </h2>
      <p className="mt-1 text-sm text-muted">{t("readonly.help")}</p>
      <dl className="mt-3 grid gap-x-6 gap-y-2 text-sm sm:grid-cols-[max-content_1fr]">
        {rows.map(([label, value]) => (
          <div key={label} className="contents">
            <dt className="text-muted">{label}</dt>
            <dd className="break-all">{value}</dd>
          </div>
        ))}
      </dl>
    </section>
  );
}
