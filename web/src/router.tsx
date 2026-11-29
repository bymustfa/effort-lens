import { createBrowserRouter, type RouteObject } from "react-router";

import { RequireAuth, RequireRole } from "@/auth";
import { Layout } from "@/components/layout/Layout";
import { ErrorState } from "@/components/States";
import { PAGES } from "@/nav";

const pages: RouteObject[] = PAGES.map((page) => ({
  path: page.path,
  lazy: async () => {
    const { default: Page } = await page.load();
    return {
      Component: () => (
        <RequireRole min={page.minRole}>
          <Page />
        </RequireRole>
      ),
    };
  },
}));

export const routes: RouteObject[] = [
  { path: "/login", lazy: async () => ({ Component: (await import("@/pages/login")).default }) },
  {
    element: (
      <RequireAuth>
        <Layout />
      </RequireAuth>
    ),
    errorElement: <ErrorState error={new Error("Page failed to load")} />,
    children: [...pages, { path: "*", lazy: async () => ({ Component: (await import("@/pages/NotFound")).default }) }],
  },
];

export const router = createBrowserRouter(routes);
