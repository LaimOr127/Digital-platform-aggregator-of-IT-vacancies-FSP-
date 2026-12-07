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
  prices: { id: string; title: string; priceLabel: string }[];
};
type Props = {
  locale?: CommercialLocale;
  state: CommercialDisplay;
  testBilling: boolean;
  canManage: boolean;
  pending: boolean;
  error?: string;
  canRetryCheckout: boolean;
  onCheckout: (priceId: string) => void;
  onRetryCheckout: () => void;
  onCancelRenewal: () => void;
  onRefresh: () => void;
};

export function CommercialView({ locale = "ru", state, testBilling, canManage, pending, error, canRetryCheckout, onCheckout, onRetryCheckout, onCancelRenewal, onRefresh }: Props) {
  const t = commercialCopy[locale];
  const [confirmCancel, setConfirmCancel] = useState(false);
  const canCancel = canManage && state.subscription === "active" && !state.renewalCancelled;
  return <div className="min-w-0 max-w-3xl space-y-5">
    <div className="flex flex-wrap items-center justify-between gap-3">
      <h1 className="text-2xl font-semibold">{t.plans}</h1>
      <Button variant="secondary" onClick={onRefresh} loading={pending}>{t.retry}</Button>
    </div>
    {testBilling && <Alert tone="info">{t.testMode}</Alert>}
    {error && <Alert>{error}</Alert>}
    {!canManage && <Alert tone="info">{t.ownerBilling}</Alert>}
    <Card className="space-y-4">
      <CardTitle>{t.effectiveRights}</CardTitle>
      <p className="text-lg font-semibold" aria-live="polite">{state.plusEffective === null ? t.rightsUnknown : state.plusEffective ? t.plusEnabled : t.plusDisabled}</p>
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
      {state.checkoutPriceLabel && <p className="tabular">{state.checkoutPriceLabel}</p>}
      {state.checkout === "pending" && <p className="text-sm text-muted">{t.pendingHint}</p>}
    </Card>}
    {canRetryCheckout && canManage && testBilling && <Button variant="secondary" loading={pending} onClick={onRetryCheckout}>{t.retryCheckout}</Button>}
    {testBilling && <div className="grid gap-4 sm:grid-cols-2">
      {state.prices.map((price) => <Card key={price.id} className="flex min-w-0 flex-col items-start gap-4">
        <CardTitle>{price.title}</CardTitle>
        <p className="text-xl font-semibold tabular">{price.priceLabel}</p>
        <Button className="mt-auto" disabled={pending || !canManage} onClick={() => onCheckout(price.id)}>{state.checkout ? t.newCheckout : t.startCheckout}</Button>
      </Card>)}
    </div>}
  </div>;
}
