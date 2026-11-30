import { useState } from "react";
import { useTranslation } from "react-i18next";
import { NavLink, Outlet } from "react-router";

import { useLogout, useMe } from "@/auth";
import { LanguageSwitcher } from "@/components/layout/LanguageSwitcher";
import { ModeBadge } from "@/components/layout/ModeBadge";
import { hasRole } from "@/lib/roles";
import { PAGES } from "@/nav";

export function navFor(role: string | undefined) {
  return PAGES.filter((page) => page.inNav && hasRole(role, page.minRole));
}

export function Layout() {
  const { t } = useTranslation();
  const me = useMe();
  const logout = useLogout();
  const [open, setOpen] = useState(false);
  const user = me.data?.user;

  return (
    <div className="min-h-screen md:grid md:grid-cols-[16rem_1fr]">
      <aside
        className={`border-r border-border bg-surface md:block ${open ? "block" : "hidden"}`}
        aria-label={t("nav.label")}
      >
        <div className="px-5 py-5 text-lg font-medium">EffortLens</div>
        <nav>
          <ul className="space-y-0.5 px-3 pb-4">
            {navFor(user?.role).map((page) => (
              <li key={page.path}>
                <NavLink
                  to={page.path}
                  end={page.path === "/"}
                  onClick={() => setOpen(false)}
                  className={({ isActive }) =>
                    `block rounded-lg px-3 py-2 text-sm transition-colors ${isActive ? "bg-surface-2 font-medium text-fg" : "text-muted hover:bg-surface-2 hover:text-fg"}`
                  }
                >
                  {t(`nav.${page.key}`)}
                </NavLink>
              </li>
            ))}
          </ul>
        </nav>
      </aside>
      <div className="min-w-0">
        <header className="flex items-center gap-3 border-b border-border bg-surface px-4 py-3">
          <button
            type="button"
            className="btn md:hidden"
            aria-expanded={open}
            onClick={() => setOpen((value) => !value)}
          >
            {t("nav.menu")}
          </button>
          {me.data ? <ModeBadge mode={me.data.mode} /> : null}
          <div className="ml-auto flex items-center gap-3">
            <LanguageSwitcher />
            {user ? (
              <span className="hidden text-sm sm:inline">
                {user.name} <span className="text-muted">· {t(`roles.${user.role}`)}</span>
              </span>
            ) : null}
            <button type="button" className="btn" onClick={() => logout.mutate()}>
              {t("actions.logout")}
            </button>
          </div>
        </header>
        <main className="mx-auto max-w-[90rem] px-6 py-8">
          <Outlet />
        </main>
      </div>
    </div>
  );
}
