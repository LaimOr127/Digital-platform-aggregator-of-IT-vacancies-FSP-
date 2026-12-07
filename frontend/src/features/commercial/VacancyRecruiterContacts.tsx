import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, errorMessage } from "../../api/errors";
import { recruiterContactsApi, type ContactDirectory, type ContactQuota, type RevealedContact } from "../../api/recruiterContacts";
import { useAuth } from "../../auth/AuthProvider";
import { Button } from "../../ui/Button";
import type { QuotaDisplay } from "./ContactQuota";
import { commercialCopy, type CommercialLocale } from "./copy";
import { RecruiterContactsView, type ContactChannel } from "./RecruiterContactsView";

export const quotaDisplay = (quota: ContactQuota): QuotaDisplay => ({
  limit: quota.limit, remaining: quota.remaining, resetAt: quota.reset_at,
  windowTimezone: quota.window_timezone, unlimited: quota.unlimited,
});

export function VacancyRecruiterContacts({ vacancyId, locale = "ru" }: { vacancyId: string; locale?: CommercialLocale }) {
  const [open, setOpen] = useState(false);
  const t = commercialCopy[locale];
  return <section className="mt-4 space-y-3">
    <Button variant="secondary" aria-expanded={open} onClick={() => setOpen(!open)}>{open ? t.closeContacts : t.contacts}</Button>
    {open && <AuthenticatedContacts key={vacancyId} vacancyId={vacancyId} locale={locale} />}
  </section>;
}

function AuthenticatedContacts({ vacancyId, locale }: { vacancyId: string; locale: CommercialLocale }) {
  const auth = useAuth();
  return auth.user && <CandidateContactsSession key={`${auth.user.id}:${vacancyId}`} vacancyId={vacancyId} locale={locale} />;
}

// No query/mutation cache or browser storage holds disclosed addresses.
export function CandidateContactsSession({ vacancyId, locale = "ru" }: { vacancyId: string; locale?: CommercialLocale }) {
  const [directory, setDirectory] = useState<ContactDirectory | null>(null);
  const [disclosed, setDisclosed] = useState<RevealedContact | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const generation = useRef(0);
  const inFlight = useRef(false);

  const refresh = useCallback(async () => {
    if (inFlight.current) return;
    const request = ++generation.current;
    inFlight.current = true;
    setDisclosed(null);
    setLoading(true);
    setError(null);
    try {
      const result = await recruiterContactsApi.list(vacancyId);
      if (generation.current === request) setDirectory(result);
    } catch (err) {
      if (generation.current === request) { setDirectory(null); setError(err); }
    } finally {
      if (generation.current === request) { inFlight.current = false; setLoading(false); }
    }
  }, [vacancyId]);

  useEffect(() => {
    void refresh();
    const revalidate = () => { if (document.visibilityState !== "hidden") void refresh(); };
    window.addEventListener("focus", revalidate);
    document.addEventListener("visibilitychange", revalidate);
    const timer = window.setInterval(revalidate, 60_000);
    return () => {
      ++generation.current;
      inFlight.current = false;
      window.clearInterval(timer);
      window.removeEventListener("focus", revalidate);
      document.removeEventListener("visibilitychange", revalidate);
    };
  }, [refresh]);

  const resetAt = directory?.quota.reset_at;
  useEffect(() => {
    if (!resetAt) return;
    const timer = window.setTimeout(() => void refresh(), Math.min(2_147_483_647, Math.max(1000, Date.parse(resetAt) - Date.now())));
    return () => window.clearTimeout(timer);
  }, [resetAt, refresh]);

  async function reveal(id: string, channel: ContactChannel) {
    if (inFlight.current) return;
    const request = ++generation.current;
    inFlight.current = true;
    setDisclosed(null);
    setBusy(true);
    setError(null);
    try {
      const result = await recruiterContactsApi.reveal(vacancyId, id, { channel });
      if (generation.current !== request) return;
      setDisclosed(result);
      setDirectory((current) => current && ({ quota: result.quota, recipients: current.recipients.map((recipient) =>
        recipient.id === result.recipient_id ? { ...recipient, previously_opened: true } : recipient) }));
    } catch (err) {
      if (generation.current !== request) return;
      setError(err);
      if (err instanceof ApiError && err.quota) {
        const quota = err.quota;
        setDirectory((current) => current && ({ ...current, quota }));
      }
      // A revoked address stays cleared, even when refreshing the directory fails.
      try {
        const current = await recruiterContactsApi.list(vacancyId);
        if (generation.current === request) setDirectory(current);
      } catch { /* Preserve the reveal error and its authoritative quota. */ }
    } finally {
      if (generation.current === request) { inFlight.current = false; setBusy(false); }
    }
  }

  return <RecruiterContactsView locale={locale} loading={loading} busy={busy}
    recipients={directory?.recipients.map((recipient) => ({ id: recipient.id, kind: recipient.kind, name: recipient.display_name, previouslyOpened: recipient.previously_opened, channels: recipient.channels })) ?? []}
    quota={directory ? quotaDisplay(directory.quota) : null}
    error={error ? errorMessage(error) : undefined} failureCode={error instanceof ApiError ? error.code : undefined}
    disclosed={disclosed ? { recipientId: disclosed.recipient_id, channel: disclosed.channel, address: disclosed.address } : null}
    onRefresh={() => void refresh()} onReveal={(id, channel) => void reveal(id, channel)} onHide={() => setDisclosed(null)} />;
}
