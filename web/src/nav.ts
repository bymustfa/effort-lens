/**
 * Every page, once. The router, the sidebar and the role guard read this list.
 * `minRole` mirrors what the page's API needs; the API is what enforces it.
 */
import type { ComponentType } from "react";

import type { Role } from "@/lib/roles";

type PageModule = { default: ComponentType };

export interface PageDef {
  /** Route path below the layout. */
  path: string;
  /** i18n key under `common:nav`. */
  key: string;
  minRole: Role;
  load: () => Promise<PageModule>;
  /** Shown in the sidebar (detail routes are not). */
  inNav?: boolean;
}

export const PAGES: PageDef[] = [
  { path: "/", key: "overview", minRole: "viewer", load: () => import("@/pages/overview"), inNav: true },
  { path: "/decisions", key: "decisions", minRole: "viewer", load: () => import("@/pages/decisions"), inNav: true },
  { path: "/decisions/:id", key: "decisions", minRole: "viewer", load: () => import("@/pages/decisions/Detail") },
  { path: "/uncertain", key: "uncertain", minRole: "lead", load: () => import("@/pages/uncertain"), inNav: true },
  { path: "/corrections", key: "corrections", minRole: "viewer", load: () => import("@/pages/corrections"), inNav: true },
  { path: "/labeling", key: "labeling", minRole: "lead", load: () => import("@/pages/labeling"), inNav: true },
  { path: "/eval", key: "eval", minRole: "lead", load: () => import("@/pages/eval"), inNav: true },
  { path: "/settings", key: "settings", minRole: "admin", load: () => import("@/pages/settings"), inNav: true },
  { path: "/jobs", key: "jobs", minRole: "admin", load: () => import("@/pages/jobs"), inNav: true },
  { path: "/notifications", key: "notifications", minRole: "viewer", load: () => import("@/pages/notifications"), inNav: true },
  { path: "/integrations", key: "integrations", minRole: "admin", load: () => import("@/pages/integrations"), inNav: true },
  { path: "/playground", key: "playground", minRole: "lead", load: () => import("@/pages/playground"), inNav: true },
  { path: "/users", key: "users", minRole: "admin", load: () => import("@/pages/users"), inNav: true },
];
