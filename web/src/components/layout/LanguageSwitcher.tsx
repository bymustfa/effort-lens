import { useTranslation } from "react-i18next";

import { useSetLanguage } from "@/auth";
import { LANGUAGES, type Language } from "@/i18n";

export function LanguageSwitcher() {
  const { t, i18n } = useTranslation();
  const setLanguage = useSetLanguage();
  return (
    <label className="flex items-center gap-1 text-sm">
      <span className="sr-only">{t("language")}</span>
      <select
        className="input py-1"
        value={i18n.language}
        onChange={(event) => setLanguage.mutate(event.target.value as Language)}
      >
        {LANGUAGES.map((lng) => (
          <option key={lng} value={lng}>
            {lng.toUpperCase()}
          </option>
        ))}
      </select>
    </label>
  );
}
