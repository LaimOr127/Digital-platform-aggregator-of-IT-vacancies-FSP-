import { useState } from "react";
import { Alert } from "../../ui/Alert";
import { Button } from "../../ui/Button";
import { Card, CardTitle } from "../../ui/Card";
import { commercialCopy, type CommercialLocale } from "./copy";

// These are display values. Subscription status and checkout status never imply rights.
export type CommercialDisplay = {
  subscription: "free" | "active" | "expired";
  plusEffective: boolean | null;
  periodEndLabel: string | null;
  renewalCancelled: boolean;
  checkout: "pending" | "confirmed" | null;
  checkoutPriceLabel: string | null;
  rights?: string[];
  checkoutId?: string;
  prices: { id: string | null; title: string; priceLabel: string; rights?: string[]; periodLabel?: string }[];
};
type Props = {
  locale?: CommercialLocale;
  state: CommercialDisplay;
  testBilling: boolean;
  checkoutAllowed: boolean;
  cancelAllowed: boolean;
  pending: boolean;
  error?: string;
  canRetryCheckout: boolean;
  onCheckout: (priceId: string) => void;
  onRetryCheckout: () => void;
  onCancelRenewal: () => void;
  onRefresh: () => void;
};

export function CommercialView({ locale = "ru", state, testBilling, checkoutAllowed, cancelAllowed, pending, error, canRetryCheckout, onCheckout, onRetryCheckout, onCancelRenewal, onRefresh }: Props) {
  const t = commercialCopy[locale];
  const [confirmCancel, setConfirmCancel] = useState(false);
  const canCancel = cancelAllowed;
  return <div className="min-w-0 max-w-3xl space-y-5">
    <div className="flex flex-wrap items-center justify-between gap-3">
      <h1 className="text-2xl font-semibold">{t.plans}</h1>
      <Button variant="secondary" onClick={onRefresh} loading={pending}>{t.retry}</Button>
    </div>
    <Alert tone="info">{t.testMode}{!testBilling && ` ${t.billingDisabled}`}</Alert>
    {error && <Alert>{error}</Alert>}
    <Card className="space-y-4">
      <CardTitle>{t.effectiveRights}</CardTitle>
      <p className="text-lg font-semibold" aria-live="polite">{state.plusEffective === null ? pending ? t.loading : t.rightsUnknown : state.plusEffective ? t.plusEnabled : t.plusDisabled}</p>
      {state.rights && <ul className="list-inside list-disc space-y-1 text-sm text-muted">{state.rights.map((right) => <li key={right}>{right}</li>)}</ul>}
      <dl className="space-y-3 text-sm">
        <div><dt className="text-muted">{t.subscription}</dt><dd>{t[state.subscription]}</dd></div>
        {state.periodEndLabel && <div><dt className="text-muted">{t.periodEnd}</dt><dd className="break-words">{state.periodEndLabel}</dd></div>}
      </dl>
      {state.renewalCancelled && <p role="status">{t.cancelled}</p>}
      {canCancel && (confirmCancel ? <div className="space-y-3 rounded-xl border border-line p-4" role="group" aria-label={t.cancelRenewal}>
        <p className="text-sm text-muted">{t.cancelHint}</p>
        <div className="flex flex-wrap gap-3">
          <Button variant="secondary" disabled={pending} onClick={() => setConfirmCancel(false)}>{t.keepRenewal}</Button>
          <Button variant="danger" loading={pending} onClick={onCancelRenewal}>{t.confirmCancel}</Button>
        </div>
      </div> : <Button variant="secondary" disabled={pending} onClick={() => setConfirmCancel(true)}>{t.cancelRenewal}</Button>)}
    </Card>
    {state.checkout && <Card className="space-y-3">
      <CardTitle>{t.checkout}</CardTitle>
      <p role="status">{t[state.checkout]}</p>
      {state.checkoutId && <p className="break-all text-sm text-muted">{t.attemptId}: {state.checkoutId}</p>}
      {state.checkoutPriceLabel && <p className="tabular">{state.checkoutPriceLabel}</p>}
      {state.checkout === "pending" && <p className="text-sm text-muted">{t.pendingHint}</p>}
    </Card>}
    {canRetryCheckout && checkoutAllowed && testBilling && <Button variant="secondary" loading={pending} onClick={onRetryCheckout}>{t.retryCheckout}</Button>}
    <div className="grid gap-4 sm:grid-cols-2">
      {state.prices.map((price) => <Card key={price.id ?? "free"} className="flex min-w-0 flex-col items-start gap-4">
        <CardTitle>{price.title}</CardTitle>
        <p className="text-xl font-semibold tabular">{price.priceLabel}</p>
        {price.periodLabel && <p className="text-sm text-muted">{price.periodLabel}</p>}
        {price.rights && <ul className="list-inside list-disc space-y-1 text-sm text-muted">{price.rights.map((right) => <li key={right}>{right}</li>)}</ul>}
        {price.id !== null && testBilling && <Button className="mt-auto" disabled={pending || !checkoutAllowed} onClick={() => price.id !== null && onCheckout(price.id)}>{state.checkout ? t.newCheckout : t.startCheckout}</Button>}
      </Card>)}
    </div>
  </div>;
}
