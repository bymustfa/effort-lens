import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { useNavigate, useSearchParams } from "react-router";

import { api, unwrap } from "@/api/client";
import { LanguageSwitcherLocal } from "@/pages/login/LanguageSwitcherLocal";
import { ErrorState, Loading } from "@/components/States";
import { ROLES, type Role } from "@/lib/roles";
import { safeNext } from "@/lib/safeNext";

export default function Login() {
  const { t } = useTranslation();
  const [params] = useSearchParams();
  const next = safeNext(params.get("next"));
  const navigate = useNavigate();
  const client = useQueryClient();
  const [role, setRole] = useState<Role>("developer");
  const [name, setName] = useState("Developer");

  const options = useQuery({
    queryKey: ["auth-options"],
    queryFn: () => unwrap(api.GET("/api/v1/auth/options")),
  });
  const devLogin = useMutation({
    mutationFn: () => unwrap(api.POST("/api/v1/auth/dev-login", { body: { name, role, slack_user_id: "UDEV" } })),
    onSuccess: async () => {
      await client.invalidateQueries({ queryKey: ["me"] });
      void navigate(next, { replace: true });
    },
  });

  return (
    <main className="flex min-h-screen items-center justify-center p-4">
      <div className="card w-full max-w-sm p-6">
        <div className="flex items-center justify-between">
          <h1 className="text-xl font-semibold">EffortLens</h1>
          <LanguageSwitcherLocal />
        </div>
        <p className="mt-1 text-sm text-muted">{t("login.subtitle")}</p>
        {params.get("error") ? (
          <p role="alert" className="mt-4 text-sm text-danger">
            {t("login.failed")}
          </p>
        ) : null}

        <div className="mt-6 space-y-4">
          {options.isPending ? <Loading /> : null}
          {options.isError ? <ErrorState error={options.error} /> : null}
          {options.data?.slack ? (
            <a
              className="btn btn-primary w-full justify-center"
              href={`/api/v1/auth/slack/login?next=${encodeURIComponent(next)}`}
            >
              {t("login.slack")}
            </a>
          ) : null}
          {options.data && !options.data.slack && !options.data.dev_login ? (
            <p className="text-sm text-muted">{t("login.notConfigured")}</p>
          ) : null}
          {options.data?.dev_login ? (
            <form
              className="space-y-3 border-t border-border pt-4"
              onSubmit={(event) => {
                event.preventDefault();
                devLogin.mutate();
              }}
            >
              <p className="text-xs font-medium uppercase text-warning">{t("login.devTitle")}</p>
              <label className="block text-sm">
                {t("login.name")}
                <input
                  className="input mt-1 w-full"
                  value={name}
                  onChange={(event) => setName(event.target.value)}
                  required
                />
              </label>
              <label className="block text-sm">
                {t("login.role")}
                <select
                  className="input mt-1 w-full"
                  value={role}
                  onChange={(event) => setRole(event.target.value as Role)}
                >
                  {ROLES.map((r) => (
                    <option key={r} value={r}>
                      {t(`roles.${r}`)}
                    </option>
                  ))}
                </select>
              </label>
              {devLogin.isError ? <ErrorState error={devLogin.error} /> : null}
              <button type="submit" className="btn w-full justify-center" disabled={devLogin.isPending}>
                {t("login.devSubmit")}
              </button>
            </form>
          ) : null}
        </div>
      </div>
    </main>
  );
}
