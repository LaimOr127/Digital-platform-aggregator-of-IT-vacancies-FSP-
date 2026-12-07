import type { FormEvent } from "react";
import type { AccountPreferences, PreferencesPatch } from "../../api/types";
import { LanguageSelect } from "../../i18n/LanguageSelect";
import { useLocale } from "../../i18n/LocaleProvider";
import { Alert } from "../../ui/Alert";
import { PageHeader } from "../../ui/AppShell";
import { Button } from "../../ui/Button";
import { Card } from "../../ui/Card";
import { Field, Input } from "../../ui/form";
import { LoadingBlock } from "../../ui/Spinner";
import { ExternalAccounts } from "./ExternalAccounts";
import { externalProviders } from "../auth/externalFlow";

export function SettingsPage() {
  const { messages: { common, preferences: copy }, preferences } = useLocale();
  const value = preferences?.value;
  return (
    <>
      <PageHeader title={common.settings} />
      <div className="grid max-w-xl gap-4">
        {preferences?.waiting && <LoadingBlock />}
        {(preferences?.readFailed || preferences?.writeFailed) && (
          <Alert>
            <div className="flex flex-wrap items-center gap-3">
              <span>{preferences.readFailed ? copy.readFailed : copy.writeFailed}</span>
              <Button variant="secondary" size="sm" loading={preferences.pending} onClick={preferences.retry}>{common.retries}</Button>
            </div>
          </Alert>
        )}
        {preferences?.saved && <p role="status" className="text-sm text-success">{copy.saved}</p>}
        {(!preferences || value) && (
          <Card>
            <h2 className="mb-2 font-semibold">{common.language}</h2>
            <p className="mb-4 text-sm text-muted">{value ? copy.languageAccount : common.languageLocal}</p>
            <LanguageSelect />
          </Card>
        )}
        {preferences && value && (
          <RegionalPreferences
            key={`${value.country}/${value.currency}/${value.timezone}`}
            value={value}
            update={preferences.update}
            pending={preferences.pending}
            disabled={preferences.readFailed}
          />
        )}
        {externalProviders.link.length > 0 && <ExternalAccounts />}
      </div>
    </>
  );
}

function RegionalPreferences({ value, update, pending, disabled }: {
  value: AccountPreferences;
  update: (patch: PreferencesPatch) => void;
  pending: boolean;
  disabled: boolean;
}) {
  const { messages: { preferences: copy } } = useLocale();

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    // Input patterns check the syntax. The server validates membership in ISO and IANA lists.
    const country = (String(form.get("country")).trim().toUpperCase() || null) as AccountPreferences["country"];
    const currency = String(form.get("currency")).trim().toUpperCase() as AccountPreferences["currency"];
    const timezone = String(form.get("timezone")).trim();
    const patch: PreferencesPatch = {};
    if (country !== value.country) patch.country = country;
    if (currency !== value.currency) patch.currency = currency;
    if (timezone !== value.timezone) patch.timezone = timezone;
    if (Object.keys(patch).length) update(patch);
  }

  return (
    <Card>
      <h2 className="mb-4 font-semibold">{copy.title}</h2>
      <form className="grid gap-4" onSubmit={submit} aria-busy={pending}>
        <fieldset className="grid gap-4" disabled={disabled || pending}>
          <Field label={copy.country} hint={copy.countryHint}>
            <Input name="country" defaultValue={value.country ?? ""} pattern="[A-Za-z]{2}" maxLength={2} spellCheck={false} />
          </Field>
          <Field label={copy.currency} hint={copy.currencyHint}>
            <Input name="currency" defaultValue={value.currency} pattern="[A-Za-z]{3}" maxLength={3} required spellCheck={false} />
          </Field>
          <Field label={copy.timezone} hint={copy.timezoneHint}>
            <Input name="timezone" defaultValue={value.timezone} maxLength={128} required spellCheck={false} />
          </Field>
        </fieldset>
        <Button type="submit" className="justify-self-start" disabled={disabled} loading={pending}>{copy.save}</Button>
      </form>
    </Card>
  );
}
