// HTTP-клиент API: токен из памяти, единый формат ошибок, автоматический refresh при 401.
import { requestLocale } from "../i18n/locale";
import { ApiError, toApiError } from "./errors";
import { session } from "./session";

const BASE = "/api/v1";
type Method = "GET" | "POST" | "PATCH" | "PUT" | "DELETE";
type QueryValue = string | number | boolean | null | undefined;
type Query = Record<string, QueryValue | readonly string[]>;
type Options = {
  body?: unknown;
  query?: Query;
  headers?: Record<string, string>;
  cache?: RequestCache;
  expectedSubject?: string;
  expectedStatus?: number;
  auth?: "once" | "anonymous";
  signal?: AbortSignal;
};

function readCookie(name: string): string | null {
  const match = document.cookie.split("; ").find((part) => part.startsWith(`${name}=`));
  return match ? decodeURIComponent(match.slice(name.length + 1)) : null;
}

function buildHeaders(extra?: Record<string, string>): Record<string, string> {
  const headers = { ...extra };
  for (const key of Object.keys(headers)) {
    if (key.toLowerCase() === "accept-language") delete headers[key];
  }
  headers["Accept-Language"] = requestLocale();
  return headers;
}

function buildUrl(path: string, query?: Query): string {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query ?? {})) {
    // список -> повтор параметра (?skills=a&skills=b), как ожидает FastAPI
    const values: QueryValue[] = Array.isArray(value) ? value : [value as QueryValue];
    for (const item of values) {
      if (item !== undefined && item !== null && item !== "") params.append(key, String(item));
    }
  }
  const qs = params.toString();
  return `${BASE}${path}${qs ? `?${qs}` : ""}`;
}

function send(method: Method, url: string, token: string | null, { body, headers: extra, cache, signal }: Options) {
  const headers = buildHeaders(extra);
  // FormData (загрузка файла): заголовок с границей частей браузер выставит сам
  const isForm = body instanceof FormData;
  if (body !== undefined && !isForm) headers["Content-Type"] = "application/json";
  if (token) headers.Authorization = `Bearer ${token}`;
  return fetch(url, {
    method,
    ...(cache ? { cache } : {}),
    headers,
    credentials: "same-origin",
    signal,
    body: body === undefined ? undefined : isForm ? body : JSON.stringify(body),
  });
}

/** ok — новый токен получен; invalid — сессии нет (401/403, нет cookie); transient — сбой сети/сервера. */
type RefreshResult = "ok" | "invalid" | "transient";

let refreshing: Promise<RefreshResult> | null = null;

/** Новый access-токен по refresh-cookie. Параллельные вызовы в вкладке делят один запрос,
 * между вкладками — блокировка Web Locks: refresh-токен одноразовый, два одновременных
 * запроса с ним сервер считает кражей и отзывает всю сессию. */
export function refreshSession(): Promise<RefreshResult> {
  refreshing ??= withCrossTabLock(doRefresh).finally(() => {
    refreshing = null;
  });
  return refreshing;
}

function withCrossTabLock<T>(fn: () => Promise<T>): Promise<T> {
  const locks = typeof navigator !== "undefined" ? navigator.locks : undefined;
  return locks ? (locks.request("itmatch-auth-refresh", fn) as Promise<T>) : fn();
}

async function doRefresh(): Promise<RefreshResult> {
  const csrf = readCookie("csrf_token");
  if (!csrf) return "invalid";
  try {
    const res = await fetch(`${BASE}/auth/refresh`, {
      method: "POST",
      credentials: "same-origin",
      headers: buildHeaders({ "X-CSRF-Token": csrf }),
    });
    if (res.status === 401 || res.status === 403) return "invalid";
    if (!res.ok) return "transient";
    session.set((await res.json()).access_token);
    return "ok";
  } catch {
    return "transient";
  }
}

const transientError = () => new ApiError(503, "session_refresh_failed", "Нет связи с сервером, попробуйте ещё раз");

export async function api<T = unknown>(method: Method, path: string, options: Options = {}): Promise<T> {
  const url = buildUrl(path, options.query);
  const readToken = () => {
    const value = options.auth === "anonymous" ? null : session.get();
    if (options.expectedSubject !== undefined && tokenSubject(value) !== options.expectedSubject) {
      throw new ApiError(401, "session_changed", "Сессия пользователя изменилась");
    }
    return value;
  };
  const token = readToken();
  let res = await send(method, url, token, options);
  if (res.status === 401 && token && options.auth !== "once") {
    // токен уже обновил параллельный запрос — повторяем с ним, без лишней ротации
    const current = readToken();
    const outcome = current && current !== token ? "ok" : await refreshSession();
    if (outcome === "transient") throw transientError();
    if (outcome === "invalid") {
      readToken();
      session.clear();
    } else {
      res = await send(method, url, readToken(), options);
    }
  }
  if (!res.ok) throw await toApiError(res);
  if (options.expectedStatus !== undefined && res.status !== options.expectedStatus) {
    throw new ApiError(res.status, "unexpected_status", "Сервер не подтвердил результат");
  }
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

/** Выход на сервере (отзыв refresh-cookie). Без csrf-cookie серверной сессии уже нет.
 * Ошибка пробрасывается: нельзя делать вид, что вышли, если cookie остался живым. */
export async function logoutRequest(): Promise<void> {
  const csrf = readCookie("csrf_token");
  if (!csrf) return;
  const res = await fetch(`${BASE}/auth/logout`, {
    method: "POST",
    credentials: "same-origin",
    headers: buildHeaders({ "X-CSRF-Token": csrf }),
  });
  if (!res.ok) throw await toApiError(res);
}

/** sub (id пользователя) из access-токена — только для сравнения, без проверки подписи. */
export function tokenSubject(token: string | null): string | null {
  try {
    const payload = token?.split(".")[1];
    if (!payload) return null;
    const json = atob(payload.replace(/-/g, "+").replace(/_/g, "/"));
    return (JSON.parse(json) as { sub?: string }).sub ?? null;
  } catch {
    return null;
  }
}

