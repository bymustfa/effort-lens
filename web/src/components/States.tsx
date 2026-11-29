import { useTranslation } from "react-i18next";

import { ApiError } from "@/api/client";

export function Loading() {
  const { t } = useTranslation();
  return (
    <div role="status" className="p-6 text-sm text-muted">
      {t("loading")}
    </div>
  );
}

export function ErrorState({ error, onRetry }: { error: unknown; onRetry?: () => void }) {
  const { t } = useTranslation();
  const message =
    error instanceof ApiError
      ? error.status === 403
        ? t("errors.forbidden")
        : error.message
      : error instanceof Error
        ? error.message
        : t("errors.unknown");
  return (
    <div role="alert" className="card border-danger/40 p-4 text-sm">
      <p className="font-medium text-danger">{t("errors.title")}</p>
      <p className="mt-1 text-muted">{message}</p>
      {onRetry ? (
        <button type="button" className="btn mt-3" onClick={onRetry}>
          {t("actions.retry")}
        </button>
      ) : null}
    </div>
  );
}

export function Empty({ children }: { children?: string }) {
  const { t } = useTranslation();
  return <p className="p-6 text-center text-sm text-muted">{children ?? t("empty")}</p>;
}
