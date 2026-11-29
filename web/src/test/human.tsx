import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { vi } from "vitest";

import { api } from "@/api/client";

export function result<T>(data: T) {
  return { data, response: new Response(null, { status: 200 }) };
}

export function me(role: string, id = 1) {
  return result({
    mode: "shadow",
    user: { id, locale: "en", name: "Ada", role, slack_user_id: "U1" },
  });
}

export function renderPage(ui: React.ReactElement) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>{ui}</MemoryRouter>
    </QueryClientProvider>,
  );
}

/** Route GET calls by path; unknown paths reject so a stray query fails the test. */
export function mockGet(routes: Record<string, unknown>) {
  return vi.spyOn(api, "GET").mockImplementation(((path: string) => {
    if (path in routes) return Promise.resolve(routes[path]);
    return Promise.reject(new Error(`unexpected GET ${path}`));
  }) as never);
}
