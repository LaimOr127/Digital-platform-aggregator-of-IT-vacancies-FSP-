const pathPattern = /^\/app\/vacancies\/[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i;

export const vacancyPath = (id: string): string => `/app/vacancies/${id}`;

export function requestedVacancy(path: string | null): string | null {
  return path && pathPattern.test(path) ? path : null;
}

export function withNext(path: string, next: string | null): string {
  return next ? `${path}?next=${encodeURIComponent(next)}` : path;
}
