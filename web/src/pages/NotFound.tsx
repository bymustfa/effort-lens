import { useTranslation } from "react-i18next";
import { Link } from "react-router";

import { PageHeader } from "@/components/PageHeader";

export default function NotFound() {
  const { t } = useTranslation();
  return (
    <>
      <PageHeader title={t("notFound.title")} />
      <Link className="text-accent underline" to="/">
        {t("notFound.home")}
      </Link>
    </>
  );
}
