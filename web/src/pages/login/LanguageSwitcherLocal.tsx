import { useTranslation } from "react-i18next";

import { LANGUAGES, rememberLanguage, type Language } from "@/i18n";

/** Before sign-in there is no user record to save the choice to. */
export function LanguageSwitcherLocal() {
  const { t, i18n } = useTranslation();
  return (
    <label className="text-sm">
      <span className="sr-only">{t("language")}</span>
      <select
        className="input py-1"
        value={i18n.language}
        onChange={(event) => {
          const lng = event.target.value as Language;
          rememberLanguage(lng);
          void i18n.changeLanguage(lng);
        }}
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
