import type { components } from "./schema";

// Единый формат ошибок API: {"error": {"code", "message", "details"?, "quota"?}}.
type ErrorDetail = { loc: (string | number)[]; msg: string };
type ErrorContext = { currentProfileVersion?: string; currentBatchVersion?: string; next?: string };
const decimalVersion = (value: unknown) => typeof value === "string" && /^(0|[1-9]\d{0,18})$/.test(value) ? value : undefined;

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
    readonly details: ErrorDetail[] = [],
    readonly quota?: components["schemas"]["ContactQuotaOut"],
    readonly context: ErrorContext = {},
  ) {
    super(message);
    this.name = "ApiError";
  }
}

export async function toApiError(res: Response): Promise<ApiError> {
  try {
    const body = await res.json();
    const { code, message, details, quota, current_profile_version, current_batch_version, next } = body.error ?? {};
    if (typeof code === "string") {
      return new ApiError(res.status, code, message ?? code, details ?? [], quota, {
        currentProfileVersion: decimalVersion(current_profile_version),
        currentBatchVersion: decimalVersion(current_batch_version),
        next: typeof next === "string" ? next : undefined,
      });
    }
  } catch {
    // не JSON (например, ошибка прокси) — ниже общий ответ
  }
  return new ApiError(res.status, `http_${res.status}`, "Сервис временно недоступен");
}

/** Ошибки валидации тела запроса -> {путь: сообщение}; вложенные поля через точку
 * ("contacts.phone"), индексы списков отбрасываются ("skills.3" -> "skills"). */
export function fieldErrors(err: unknown): Record<string, string> {
  if (!(err instanceof ApiError)) return {};
  const result: Record<string, string> = {};
  for (const detail of err.details) {
    const [where, ...path] = detail.loc;
    const field = path.filter((part) => typeof part === "string").join(".");
    if (where === "body" && field && !(field in result)) result[field] = detail.msg;
  }
  return result;
}

/** Текст ошибки для интерфейса (сообщения API начинаются со строчной буквы). */
export function errorMessage(err: unknown): string {
  if (!(err instanceof ApiError)) return "Не удалось связаться с сервером";
  return err.message.charAt(0).toUpperCase() + err.message.slice(1);
}
