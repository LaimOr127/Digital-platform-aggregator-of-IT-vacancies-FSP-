import { useCallback, useEffect, useRef, useState } from "react";
import { commercialApi, type CommercialCatalog, type CommercialRights, type CommercialSubscription, type TestCheckout } from "../../api/commercial";
import { ApiError, errorMessage } from "../../api/errors";
import { useAuth } from "../../auth/AuthProvider";
import { Alert } from "../../ui/Alert";
import { Button } from "../../ui/Button";
import { CommercialView } from "./CommercialView";
import { commercialCopy, type CommercialLocale } from "./copy";
import { windowDate } from "./ContactQuota";

type Attempt = { key: string; priceId: string; checkoutId?: string };
function readAttempt(accountKey: string): Attempt | null {
  try {
    const value: unknown = JSON.parse(sessionStorage.getItem(accountKey) ?? "null");
    if (!value || typeof value !== "object" || !("key" in value) || !("priceId" in value)) return null;
    if (typeof value.key !== "string" || typeof value.priceId !== "string") return null;
    if ("checkoutId" in value && typeof value.checkoutId !== "string") return null;
    return value as Attempt;
  } catch { return null; }
}

const rightLabels: Record<CommercialLocale, Record<string, string>> = {
  ru: { profile: "Профиль", manual_applications: "Ручные отклики", company_replies: "Ответы компаний", recruiter_contacts: "Контакты рекрутеров", unlimited_recruiter_contacts: "Безлимитная квота новых контактов", vacancies: "Вакансии", applications: "Отклики", interviews: "Собеседования", company_reporting: "Отчётность компании" },
  en: { profile: "Profile", manual_applications: "Manual applications", company_replies: "Company replies", recruiter_contacts: "Recruiter contacts", unlimited_recruiter_contacts: "Unlimited new-contact quota", vacancies: "Job posts", applications: "Applications", interviews: "Interviews", company_reporting: "Company reporting" },
};

export function CommercialPage({ locale = "ru" }: { locale?: CommercialLocale }) {
  const auth = useAuth();
  const key = auth.user ? `itmatch.checkout:${auth.user.id}:${auth.user.company_id ?? "personal"}` : null;
  return key && <CommercialSession key={key} accountKey={key} locale={locale} />;
}

export function CommercialSession({ accountKey, locale = "ru" }: { accountKey: string; locale?: CommercialLocale }) {
  const t = commercialCopy[locale];
  const [catalog, setCatalog] = useState<CommercialCatalog | null>(null);
  const [subscription, setSubscription] = useState<CommercialSubscription | null>(null);
  const [rights, setRights] = useState<CommercialRights | null>(null);
  const [checkout, setCheckout] = useState<TestCheckout | null>(null);
  const [pending, setPending] = useState(true);
  const [error, setError] = useState<unknown>(null);
  const attempt = useRef<Attempt | null>(readAttempt(accountKey));
  const generation = useRef(0);
  const inFlight = useRef(false);

  function saveAttempt(value: Attempt) {
    attempt.current = value;
    // Only retry metadata is persisted. Rights always come from a fresh server read.
    try { sessionStorage.setItem(accountKey, JSON.stringify(value)); } catch { /* In-memory retry still works. */ }
  }

  const readState = useCallback(async (request: number) => {
    const result = await Promise.all([commercialApi.catalog(), commercialApi.subscription(), commercialApi.rights()]);
    if (generation.current !== request) return;
    setCatalog(result[0]); setSubscription(result[1]); setRights(result[2]);
  }, []);

  const refresh = useCallback(async () => {
    if (inFlight.current) return;
    const request = ++generation.current;
    inFlight.current = true; setPending(true); setError(null); setRights(null);
    try {
      await readState(request);
      const id = attempt.current?.checkoutId;
      if (id) {
        const value = await commercialApi.readCheckout(id);
        if (generation.current === request) setCheckout(value);
      }
    } catch (err) { if (generation.current === request) setError(err); }
    finally { if (generation.current === request) { inFlight.current = false; setPending(false); } }
  }, [readState]);

  useEffect(() => {
    void refresh();
    const revalidate = () => { if (document.visibilityState !== "hidden") void refresh(); };
    window.addEventListener("focus", revalidate);
    document.addEventListener("visibilitychange", revalidate);
    return () => { ++generation.current; inFlight.current = false; window.removeEventListener("focus", revalidate); document.removeEventListener("visibilitychange", revalidate); };
  }, [refresh]);

  const periodEnd = subscription?.period_end;
  useEffect(() => {
    if (!periodEnd || Date.parse(periodEnd) <= Date.now()) return;
    const deadline = Date.parse(periodEnd);
    let timer: number;
    const checkDeadline = () => {
      const remaining = deadline - Date.now();
      if (remaining > 0) {
        timer = window.setTimeout(checkDeadline, Math.min(2_147_483_647, remaining));
      } else if (inFlight.current) {
        // A pre-expiry response must not consume the deadline refresh.
        timer = window.setTimeout(checkDeadline, 1000);
      } else {
        void refresh();
      }
    };
    checkDeadline();
    return () => window.clearTimeout(timer);
  }, [periodEnd, refresh]);

  async function startCheckout(priceId?: string) {
    if (inFlight.current || !subscription?.checkout_allowed) return;
    if (priceId !== undefined) { saveAttempt({ priceId, key: crypto.randomUUID() }); setCheckout(null); }
    const current = attempt.current;
    if (!current) return;
    const request = ++generation.current;
    inFlight.current = true; setPending(true); setError(null); setRights(null);
    try {
      const value = await commercialApi.checkout({ price_id: current.priceId }, current.key);
      if (generation.current !== request) return;
      saveAttempt({ ...current, checkoutId: value.id });
      setCheckout(value);
      await readState(request);
    } catch (err) {
      if (generation.current !== request) return;
      setError(err);
      try { await readState(request); } catch { /* Keep rights unknown and the original error. */ }
    } finally { if (generation.current === request) { inFlight.current = false; setPending(false); } }
  }

  async function cancel() {
    if (inFlight.current || !subscription?.cancel_allowed) return;
    const request = ++generation.current;
    inFlight.current = true; setPending(true); setError(null); setRights(null);
    try {
      const value = await commercialApi.cancel();
      if (generation.current !== request) return;
      setSubscription(value);
      await readState(request);
    } catch (err) { if (generation.current === request) setError(err); }
    finally { if (generation.current === request) { inFlight.current = false; setPending(false); } }
  }

  const message = error instanceof ApiError && error.status === 409 ? t.planConflict : error ? errorMessage(error) : undefined;
  if (!subscription || !catalog) return <div className="space-y-4"><h1 className="text-2xl font-semibold">{t.plans}</h1>
    {message ? <Alert>{message}</Alert> : <p role="status">{t.loading}</p>}
    <Button onClick={() => void refresh()} loading={pending}>{t.retry}</Button></div>;
  const money = (minor: number, currency: string) => new Intl.NumberFormat(locale, { style: "currency", currency }).format(minor / 100);
  const labels = (items: string[]) => items.map((right) => rightLabels[locale][right] ?? right);
  const policy = catalog.candidate_contact_policy;
  return <div className="space-y-5">
    <CommercialView locale={locale} testBilling={subscription.test_billing_enabled}
      checkoutAllowed={subscription.checkout_allowed} cancelAllowed={subscription.cancel_allowed} pending={pending} error={message}
      canRetryCheckout={Boolean(attempt.current)} onCheckout={(id) => void startCheckout(id)} onRetryCheckout={() => void startCheckout()}
      onCancelRenewal={() => void cancel()} onRefresh={() => void refresh()}
      state={{ subscription: subscription.status, plusEffective: rights ? rights.plan === "plus" : null, rights: rights ? labels(rights.rights) : undefined,
        periodEndLabel: periodEnd ? `${windowDate(periodEnd, "UTC", locale)} (UTC)` : null, renewalCancelled: subscription.cancel_at_period_end,
        checkout: checkout?.status ?? null, checkoutId: checkout?.id, checkoutPriceLabel: checkout ? money(checkout.amount_minor, checkout.currency) : null,
        prices: catalog.plans.map((plan) => ({ id: plan.price_id, title: plan.plan === "plus" ? "Plus" : t.free, priceLabel: money(plan.amount_minor, plan.currency), rights: labels(plan.rights), periodLabel: plan.period_days ? `${plan.period_days} ${t.days}` : undefined })) }} />
    <p className="max-w-3xl text-sm text-muted">{t.policy} {policy.list_per_minute} {t.viewsMinute}, {policy.reveal_per_minute} {t.revealsMinute}.</p>
  </div>;
}
