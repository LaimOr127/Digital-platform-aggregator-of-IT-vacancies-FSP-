import { useState } from "react";
import type { ContactChannelKind, RecipientKind } from "../../api/recruiterContacts";
import { Alert } from "../../ui/Alert";
import { Button } from "../../ui/Button";
import { Card, CardTitle } from "../../ui/Card";
import { ContactQuota, type QuotaDisplay } from "./ContactQuota";
import { commercialCopy, type CommercialLocale } from "./copy";

export type ContactChannel = ContactChannelKind;
// Presentation data deliberately excludes addresses; only an explicit reveal supplies one.
export type RecipientDisplay = {
  id: string;
  name: string;
  kind: RecipientKind;
  previouslyOpened: boolean;
  channels: ContactChannel[];
};
type Props = {
  locale?: CommercialLocale;
  recipients: RecipientDisplay[];
  quota: QuotaDisplay | null;
  loading: boolean;
  busy: boolean;
  error?: string;
  failureCode?: string;
  disclosed: { recipientId: string; channel: ContactChannel; address: string } | null;
  onReveal: (id: string, channel: ContactChannel) => void;
  onHide: () => void;
  onRefresh: () => void;
};

export function RecruiterContactsView({ locale = "ru", recipients, quota, loading, busy, error, failureCode, disclosed, onReveal, onHide, onRefresh }: Props) {
  const t = commercialCopy[locale];
  const exhausted = quota !== null && !quota.unlimited && quota.remaining === 0;
  return <Card className="min-w-0 space-y-4">
    <div className="flex flex-wrap items-center justify-between gap-3">
      <CardTitle>{t.contacts}</CardTitle>
      <Button variant="secondary" onClick={onRefresh} loading={loading} disabled={busy}>{t.retry}</Button>
    </div>
    {quota && <ContactQuota quota={quota} locale={locale} />}
    {loading && <p role="status">{t.loading}</p>}
    {failureCode === "rate_limited" ? <Alert>{t.rateLimited}</Alert> : error && <Alert>{error}</Alert>}
    {(exhausted || failureCode === "contact_quota_exceeded") && <Alert tone="info">{t.exhausted}</Alert>}
    {!loading && !error && recipients.length === 0 && <p className="text-sm text-muted">{t.empty}</p>}
    <ul className="divide-y divide-line">
      {recipients.map((recipient) => <li key={recipient.id} className="space-y-3 py-4 first:pt-0 last:pb-0">
        <p className="break-words font-medium">{recipient.name}</p>
        <p className="text-sm text-muted">{t[recipient.kind]}</p>
        {recipient.previouslyOpened && <p className="text-sm text-muted">{t.previouslyOpened}</p>}
        <div className="flex flex-wrap gap-2">
          {recipient.channels.map((channel) => <Button key={channel} variant="secondary" size="sm"
            disabled={busy || loading || quota === null || (exhausted && !recipient.previouslyOpened)}
            onClick={() => onReveal(recipient.id, channel)}>
            {recipient.previouslyOpened ? t.reopen : t.reveal}: {t[channel]}
          </Button>)}
        </div>
        {!loading && !error && !failureCode && disclosed?.recipientId === recipient.id && recipient.channels.includes(disclosed.channel) &&
          <DisclosedAddress key={`${recipient.id}:${disclosed.channel}:${disclosed.address}`} address={disclosed.address} locale={locale} onHide={onHide} />}
      </li>)}
    </ul>
  </Card>;
}

function DisclosedAddress({ address, locale, onHide }: { address: string; locale: CommercialLocale; onHide: () => void }) {
  const t = commercialCopy[locale];
  const [copyState, setCopyState] = useState<"idle" | "copied" | "failed">("idle");
  async function copy() {
    try {
      await navigator.clipboard.writeText(address);
      setCopyState("copied");
    } catch { setCopyState("failed"); }
  }
  return <div className="space-y-3 rounded-xl border border-accent/30 p-3">
    <p className="break-all select-text" aria-live="polite">{address}</p>
    <div className="flex flex-wrap gap-2">
      <Button size="sm" onClick={copy}>{copyState === "copied" ? t.copied : t.copy}</Button>
      <Button size="sm" variant="ghost" onClick={onHide}>{t.hide}</Button>
    </div>
    {copyState === "failed" && <p role="status" className="text-sm text-muted">{t.copyFailed}</p>}
  </div>;
}
