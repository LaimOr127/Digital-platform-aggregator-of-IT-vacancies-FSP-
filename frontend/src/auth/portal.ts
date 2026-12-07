import type { UserRole } from "../api/types";

export const PORTALS: Record<UserRole, { path: string; title: string }> = {
  candidate: { path: "/app", title: "Кабинет кандидата" },
  employer: { path: "/company", title: "Кабинет компании" },
  admin: { path: "/admin", title: "Модерация" },
};

export const portalPath = (role: UserRole) => PORTALS[role].path;

export function internalPortalNext(next: string | null | undefined): string | null {
  if (!next || next.length > 2048 || /[\\\u0000-\u001f\u007f]/.test(next) || next.includes("#")) return null;
  const path = next.split("?", 1)[0];
  if (!/^\/(app|company|admin)(\/|$)/.test(path) || path.includes("%") || /(?:^|\/)\.{1,2}(?:\/|$)/.test(path)) return null;
  return next;
}

/** Куда вернуть после входа: только внутренний путь своего портала (без open redirect). */
export function safeNext(next: string | null, role: UserRole): string {
  const home = portalPath(role);
  const allowed = internalPortalNext(next);
  const path = allowed?.split("?", 1)[0];
  return allowed && (path === home || path?.startsWith(`${home}/`)) ? allowed : home;
}
