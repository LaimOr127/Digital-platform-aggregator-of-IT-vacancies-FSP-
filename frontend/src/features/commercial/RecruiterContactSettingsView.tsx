import { Alert } from "../../ui/Alert";
import { Button } from "../../ui/Button";
import { Card, CardTitle } from "../../ui/Card";
import { Field, Input, Select, Switch } from "../../ui/form";
import { commercialCopy, type CommercialLocale } from "./copy";
import type { ContactChannel } from "./RecruiterContactsView";

// Local form values, not API request types. The adapter owns serialization.
export type ConsentDraft = { accepting: boolean; visibility: "vacancy" | "application" };
export type ChannelDraft = { channel: ContactChannel; address: string; showAddress: boolean; relayMessage: boolean; notify: boolean };
type Props = {
  locale?: CommercialLocale;
  kind: "recruiter" | "company_inbox";
  access: "loading" | "forbidden" | "error" | "unconfigured" | "ready";
  editable: boolean;
  pending: boolean;
  error?: string;
  consent: ConsentDraft;
  channel: ChannelDraft;
  channelExists: boolean;
  onConsentChange: (value: ConsentDraft) => void;
  onChannelChange: (value: ChannelDraft) => void;
  onSaveConsent: () => void;
  onSaveChannel: () => void;
  onRemoveChannel: () => void;
  onRefresh?: () => void;
};

export function RecruiterContactSettingsView({ locale = "ru", kind, access, editable, pending, error, consent, channel, channelExists, onConsentChange, onChannelChange, onSaveConsent, onSaveChannel, onRemoveChannel, onRefresh }: Props) {
  const t = commercialCopy[locale];
  return <Card className="min-w-0 space-y-5">
    <CardTitle>{t[kind]}</CardTitle>
    {onRefresh && <Button variant="secondary" onClick={onRefresh} disabled={pending || access === "loading"}>{t.retry}</Button>}
    {error && access !== "forbidden" && <Alert>{error}</Alert>}
    {access === "loading" ? <p role="status">{t.loading}</p> : access === "forbidden" ? <Alert>{kind === "company_inbox" ? t.ownerOnly : t.unavailable}</Alert> : access === "error" ? null : <>
      {!editable && <Alert tone="info">{kind === "company_inbox" ? t.ownerOnly : t.unavailable}</Alert>}
      {access === "unconfigured" && <p className="text-sm text-muted">{t.unconfigured}</p>}
      <form onSubmit={(event) => { event.preventDefault(); if (editable && !pending) onSaveConsent(); }}>
        <fieldset disabled={!editable || pending} className="space-y-4 disabled:opacity-60">
          <legend className="mb-3 font-medium">{t.consent}</legend>
          <Switch label={t.accepting} description={t.acceptingHint} checked={consent.accepting} onChange={(e) => onConsentChange({ ...consent, accepting: e.target.checked })} />
          <Field label={t.visibility}>
            <Select value={consent.visibility} options={(["vacancy", "application"] as const).map((value) => ({ value, label: t[value] }))}
              onChange={(e) => onConsentChange({ ...consent, visibility: e.target.value as ConsentDraft["visibility"] })} />
          </Field>
          <Button type="submit" loading={pending}>{t.saveConsent}</Button>
        </fieldset>
      </form>
      <form onSubmit={(event) => { event.preventDefault(); if (editable && !pending) onSaveChannel(); }} className="border-t border-line pt-5">
        <fieldset disabled={!editable || pending} className="grid min-w-0 gap-4 disabled:opacity-60 sm:grid-cols-2">
          <legend className="mb-3 font-medium">{t.channel}</legend>
          <Field label={t.channel}>
            <Select value={channel.channel} options={(["email", "phone", "telegram"] as const).map((value) => ({ value, label: t[value] }))}
              onChange={(e) => onChannelChange({ ...channel, channel: e.target.value as ContactChannel })} />
          </Field>
          <Field label={t.address}>
            <Input required value={channel.address} type={channel.channel === "email" ? "email" : channel.channel === "phone" ? "tel" : "text"}
              onChange={(e) => onChannelChange({ ...channel, address: e.target.value })} />
          </Field>
          <Switch label={t.showAddress} checked={channel.showAddress} onChange={(e) => onChannelChange({ ...channel, showAddress: e.target.checked })} />
          <Switch label={t.relay} checked={channel.relayMessage} onChange={(e) => onChannelChange({ ...channel, relayMessage: e.target.checked })} />
          <Switch label={t.notify} checked={channel.notify} onChange={(e) => onChannelChange({ ...channel, notify: e.target.checked })} />
          <div className="flex flex-wrap gap-3 sm:col-span-2">
            <Button type="submit" loading={pending} disabled={!channel.address.trim()}>{t.saveChannel}</Button>
            {channelExists && <Button variant="danger" disabled={pending} onClick={onRemoveChannel}>{t.removeChannel}</Button>}
          </div>
        </fieldset>
      </form>
    </>}
  </Card>;
}
