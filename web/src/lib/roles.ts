/** Mirrors effortlens.db.models.Role. The API enforces roles; the UI only hides what would fail. */
export const ROLES = ["viewer", "lead", "admin", "developer"] as const;
export type Role = (typeof ROLES)[number];

export function rank(role: string): number {
  return ROLES.indexOf(role as Role);
}

export function hasRole(role: string | undefined, min: Role): boolean {
  return role !== undefined && rank(role) >= rank(min);
}
