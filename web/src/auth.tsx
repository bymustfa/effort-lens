import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { Navigate, useLocation } from "react-router";

import { api, ApiError, unwrap, type Schemas } from "@/api/client";
import { ErrorState, Loading } from "@/components/States";
import i18n, { rememberLanguage, type Language } from "@/i18n";
import { hasRole, type Role } from "@/lib/roles";

export type Me = Schemas["Me"];

export function useMe() {
  return useQuery({
    queryKey: ["me"],
    queryFn: () => unwrap(api.GET("/api/v1/auth/me")),
    staleTime: 60_000,
  });
}

export function useLogout() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: () => unwrap(api.POST("/api/v1/auth/logout")),
    onSuccess: () => {
      client.clear();
      window.location.assign("/login");
    },
  });
}

export function useSetLanguage() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: async (locale: Language) => {
      await i18n.changeLanguage(locale);
      rememberLanguage(locale);
      return unwrap(api.PATCH("/api/v1/auth/me", { body: { locale } }));
    },
    onSuccess: () => client.invalidateQueries({ queryKey: ["me"] }),
  });
}

/** Signed-in area: sends anonymous visitors to /login and applies the user's language. */
export function RequireAuth({ children }: { children: ReactNode }) {
  const me = useMe();
  const location = useLocation();
  const locale = me.data?.user.locale;

  useEffect(() => {
    if ((locale === "en" || locale === "tr") && locale !== i18n.language) {
      void i18n.changeLanguage(locale);
    }
  }, [locale]);

  if (me.isPending) return <Loading />;
  if (me.error instanceof ApiError && me.error.status === 401) {
    const next = location.pathname + location.search;
    return <Navigate to={`/login?next=${encodeURIComponent(next)}`} replace />;
  }
  if (me.isError) return <ErrorState error={me.error} />;
  return <>{children}</>;
}

/** Hides a page the user's role cannot use. The API refuses it anyway. */
export function RequireRole({ min, children }: { min: Role; children: ReactNode }) {
  const { t } = useTranslation();
  const me = useMe();
  if (!hasRole(me.data?.user.role, min)) {
    return (
      <div role="alert" className="card p-6">
        <h1 className="text-lg font-semibold">{t("forbidden.title")}</h1>
        <p className="mt-1 text-muted">{t("forbidden.body", { role: t(`roles.${min}`) })}</p>
      </div>
    );
  }
  return <>{children}</>;
}
