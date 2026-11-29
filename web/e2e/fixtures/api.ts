import type { APIRequestContext, BrowserContext } from "@playwright/test";

export type Role = "viewer" | "lead" | "admin" | "developer";

export const CSRF = { "X-EffortLens-CSRF": "1" };

/**
 * Dev sign-in as a role. One user per role (never the shared `UDEV`), so a
 * sign-in in one test cannot change the role of another test's user.
 * The cookie lands in the context's jar, shared by `context.request` and its pages.
 */
export async function signIn(target: BrowserContext | APIRequestContext, role: Role): Promise<void> {
  const request = "request" in target ? target.request : target;
  const res = await request.post("/api/v1/auth/dev-login", {
    headers: CSRF,
    data: { name: `E2E ${role}`, role, slack_user_id: `E2E-${role}` },
  });
  if (!res.ok()) throw new Error(`dev-login as ${role} failed: ${res.status()} ${await res.text()}`);
}

export interface Decision {
  id: number;
  ticket_id: string;
  status: string;
  ces: number | null;
  uncertain: boolean;
  mode: string;
  business_impact: string | null;
  escalation_reason: string | null;
  created_at: string;
}

export async function listDecisions(
  request: APIRequestContext,
  query: Record<string, string | number | boolean> = {},
): Promise<Decision[]> {
  const params = new URLSearchParams({ limit: "200", ...Object.fromEntries(Object.entries(query).map(([k, v]) => [k, String(v)])) });
  const res = await request.get(`/api/v1/decisions?${params}`);
  if (!res.ok()) throw new Error(`list decisions failed: ${res.status()} ${await res.text()}`);
  return ((await res.json()) as { items: Decision[] }).items;
}

export interface SettingsOut {
  version: number;
  effective: { mode: string; escalation: { threshold: number } };
}

export async function getSettings(request: APIRequestContext): Promise<SettingsOut> {
  const res = await request.get("/api/v1/settings");
  if (!res.ok()) throw new Error(`get settings failed: ${res.status()} ${await res.text()}`);
  return (await res.json()) as SettingsOut;
}
