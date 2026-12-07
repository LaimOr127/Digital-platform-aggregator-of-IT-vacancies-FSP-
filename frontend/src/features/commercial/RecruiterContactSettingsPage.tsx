import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, errorMessage } from "../../api/errors";
import { recruiterContactsApi, type ManagedRecipient, type RecipientKind } from "../../api/recruiterContacts";
import { useAuth } from "../../auth/AuthProvider";
import { commercialCopy, type CommercialLocale } from "./copy";
import { RecruiterContactSettingsView, type ChannelDraft, type ConsentDraft } from "./RecruiterContactSettingsView";
import type { ContactChannel } from "./RecruiterContactsView";

const emptyChannel = (channel: ContactChannel): ChannelDraft => ({ channel, address: "", showAddress: false, relayMessage: false, notify: false });

export function RecruiterContactSettingsPage({ locale = "ru" }: { locale?: CommercialLocale }) {
  const auth = useAuth();
  return auth.user && <div className="max-w-3xl space-y-5" key={auth.user.id}>
    <h1 className="text-2xl font-semibold">{commercialCopy[locale].contactSettings}</h1>
    <RecruiterContactSettingsSession kind="recruiter" locale={locale} />
    <RecruiterContactSettingsSession kind="company_inbox" locale={locale} />
  </div>;
}

export function RecruiterContactSettingsSession({ kind, locale = "ru" }: { kind: RecipientKind; locale?: CommercialLocale }) {
  const [recipient, setRecipient] = useState<ManagedRecipient | null>(null);
  const [access, setAccess] = useState<"loading" | "ready" | "unconfigured" | "forbidden" | "error">("loading");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [consent, setConsent] = useState<ConsentDraft>({ accepting: false, visibility: "vacancy" });
  const [channel, setChannel] = useState<ChannelDraft>(() => emptyChannel("email"));
  const selected = useRef<ContactChannel>("email");
  const generation = useRef(0);
  const inFlight = useRef(false);

  function selectChannel(value: ContactChannel, current: ManagedRecipient | null) {
    selected.current = value;
    const existing = current?.channels.find((item) => item.channel === value);
    setChannel(existing ? { channel: value, address: existing.address, showAddress: existing.show_address, relayMessage: existing.relay_message, notify: existing.notify } : emptyChannel(value));
  }

  const apply = useCallback((result: ManagedRecipient) => {
    setRecipient(result);
    setConsent({ accepting: result.accepting, visibility: result.visibility });
    selectChannel(selected.current, result);
    setAccess("ready");
  }, []);

  const load = useCallback(async () => {
    if (inFlight.current) return;
    const request = ++generation.current;
    inFlight.current = true;
    setAccess("loading");
    setError(null);
    setRecipient(null);
    setChannel(emptyChannel(selected.current));
    try {
      const result = await recruiterContactsApi.get(kind);
      if (generation.current === request) apply(result);
    } catch (err) {
      if (generation.current !== request) return;
      if (err instanceof ApiError && err.status === 404 && err.code === "not_found") {
        setConsent({ accepting: false, visibility: "vacancy" });
        setAccess("unconfigured");
      } else {
        setAccess(err instanceof ApiError && err.status === 403 ? "forbidden" : "error");
        setError(err);
      }
    } finally {
      if (generation.current === request) inFlight.current = false;
    }
  }, [kind, apply]);

  useEffect(() => {
    void load();
    return () => { ++generation.current; inFlight.current = false; };
  }, [load]);

  async function mutate(action: () => Promise<ManagedRecipient>) {
    if (inFlight.current || (access !== "ready" && access !== "unconfigured")) return;
    const request = ++generation.current;
    inFlight.current = true;
    setPending(true);
    setError(null);
    try {
      const result = await action();
      if (generation.current === request) apply(result);
    } catch (err) {
      if (generation.current !== request) return;
      setError(err);
      if (err instanceof ApiError && err.status === 403) {
        setRecipient(null);
        setChannel(emptyChannel(selected.current));
        setAccess("forbidden");
      }
    } finally {
      if (generation.current === request) { inFlight.current = false; setPending(false); }
    }
  }

  return <RecruiterContactSettingsView locale={locale} kind={kind} access={access}
    editable={access === "ready" || access === "unconfigured"} pending={pending} error={error ? errorMessage(error) : undefined}
    consent={consent} channel={channel} channelExists={Boolean(recipient?.channels.some((item) => item.channel === channel.channel))}
    onConsentChange={setConsent} onChannelChange={(value) => value.channel === channel.channel ? setChannel(value) : selectChannel(value.channel, recipient)}
    onRefresh={() => void load()}
    onSaveConsent={() => void mutate(() => recruiterContactsApi.consent(kind, consent))}
    onSaveChannel={() => void mutate(() => recruiterContactsApi.upsert(kind, channel.channel, { address: channel.address, show_address: channel.showAddress, relay_message: channel.relayMessage, notify: channel.notify }))}
    onRemoveChannel={() => void mutate(() => recruiterContactsApi.remove(kind, channel.channel))} />;
}
