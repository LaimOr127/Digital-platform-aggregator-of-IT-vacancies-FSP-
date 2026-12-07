import { useState, type FormEvent } from "react";
import { ApiError } from "../../api/errors";
import { useScreenCopy } from "../../i18n/useScreenCopy";
import { Alert } from "../../ui/Alert";
import { Button } from "../../ui/Button";
import { Dialog } from "../../ui/Dialog";
import { Field, PasswordInput } from "../../ui/form";
import { externalProviders, providerName, startExternal, startLink, type ExternalProvider } from "./externalFlow";

export function ExternalLoginButtons({ next }: { next: string | null }) {
  if (!externalProviders.login.length) return null;
  return (
    <div className="mt-5 grid gap-3 border-t border-line pt-5">
      {externalProviders.login.map((provider) => <AuthorizeButton key={provider.id} provider={provider} purpose="login" next={next} />)}
    </div>
  );
}

export function AuthorizeButton({ provider, purpose, next }: {
  provider: ExternalProvider;
  purpose: "login" | "import_profile";
  next: string | null;
}) {
  const t = useScreenCopy();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(false);
  async function begin() {
    setBusy(true);
    setError(false);
    try {
      await startExternal(purpose, provider, next);
    } catch {
      setError(true);
      setBusy(false);
    }
  }

  return (
    <div className="grid gap-2">
      <Button variant="secondary" loading={busy} onClick={() => void begin()}>
        {t(purpose === "login" ? "Войти через {provider}" : "Дать согласие через {provider}", { provider: providerName(provider.id) })}
      </Button>
      {error && <Alert>{t("Не удалось открыть страницу провайдера. Попробуйте ещё раз.")}</Alert>}
    </div>
  );
}

export function LinkExternalButton({ provider, next }: { provider: ExternalProvider; next: string }) {
  const t = useScreenCopy();
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<"credentials" | "connection" | null>(null);
  const label = t("Привязать {provider}", { provider: providerName(provider.id) });

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const input = event.currentTarget.elements.namedItem("current_password");
    if (busy || !(input instanceof HTMLInputElement) || !input.value) return;
    setBusy(true);
    setError(null);
    const request = startLink(provider, next, input.value);
    input.value = "";
    try {
      await request;
      setOpen(false);
    } catch (err) {
      setError(err instanceof ApiError && (err.code === "wrong_password" || [400, 401, 422].includes(err.status)) ? "credentials" : "connection");
      input.focus();
    } finally {
      setBusy(false);
    }
  }

  return (
    <div>
      <Button variant="secondary" onClick={() => { setError(null); setOpen(true); }}>{label}</Button>
      {open && (
        <Dialog open title={label} onClose={() => setOpen(false)} busy={busy} initialFocus="[name=current_password]">
          <form onSubmit={(event) => void submit(event)} className="grid gap-4">
            {error && <Alert>{t(error === "credentials" ? "Не удалось подтвердить пароль. Проверьте его и попробуйте ещё раз." : "Не удалось открыть страницу провайдера. Попробуйте ещё раз.")}</Alert>}
            <Field label={t("Текущий пароль IT Match")} hint={t("Пароль подтверждает привязку в IT Match.")}>
              <PasswordInput name="current_password" autoComplete="current-password" maxLength={128} required />
            </Field>
            <div className="flex flex-wrap justify-end gap-2">
              <Button variant="secondary" disabled={busy} onClick={() => setOpen(false)}>{t("Отмена")}</Button>
              <Button type="submit" loading={busy}>{t("Продолжить")}</Button>
            </div>
          </form>
        </Dialog>
      )}
    </div>
  );
}
