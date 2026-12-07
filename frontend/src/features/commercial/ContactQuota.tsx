import { commercialCopy, type CommercialLocale } from "./copy";

// UI input only; the API adapter must use the generated FastAPI types.
export type QuotaDisplay = {
  limit: number | null;
  remaining: number | null;
  resetAt: string | null;
  windowTimezone: string;
  unlimited: boolean;
};

export function windowDate(value: string, timeZone: string, locale: CommercialLocale) {
  return new Intl.DateTimeFormat(locale, { dateStyle: "medium", timeStyle: "short", timeZone }).format(new Date(value));
}

export function ContactQuota({ quota, locale = "ru" }: { quota: QuotaDisplay; locale?: CommercialLocale }) {
  const t = commercialCopy[locale];
  return <div className="space-y-2 rounded-2xl border border-line bg-bg/40 p-4" aria-live="polite">
    <p className="font-medium">{t.quota}</p>
    <p className="text-lg font-semibold tabular">{quota.unlimited ? t.unlimited : `${t.remaining}: ${quota.remaining ?? "—"} ${t.of} ${quota.limit ?? "—"}`}</p>
    {quota.resetAt && <p className="break-words text-sm text-muted">{t.resets}: <time dateTime={quota.resetAt}>{windowDate(quota.resetAt, quota.windowTimezone, locale)}</time> ({quota.windowTimezone})</p>}
    <p className="text-sm text-muted">{t.quotaHint}</p>
  </div>;
}
