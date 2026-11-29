import { useTranslation } from "react-i18next";
import { useParams } from "react-router";

import { PageHeader } from "@/components/PageHeader";

export default function DecisionDetail() {
  const { t } = useTranslation();
  const { id } = useParams();
  return <PageHeader title={`${t("nav.decisions")} #${id ?? ""}`} subtitle={t("comingSoon")} />;
}
