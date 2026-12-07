import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useLocation } from "react-router";
import { ApiError } from "../../api/errors";
import { externalApi } from "../../api/imports";
import { useAuth } from "../../auth/AuthProvider";
import { useScreenCopy } from "../../i18n/useScreenCopy";
import { Alert } from "../../ui/Alert";
import { Button } from "../../ui/Button";
import { Card, CardTitle } from "../../ui/Card";
import { ConfirmDialog } from "../../ui/ConfirmDialog";
import { LoadingBlock } from "../../ui/Spinner";
import { LinkExternalButton } from "../auth/ExternalActions";
import { externalProviders, providerName } from "../auth/externalFlow";

export function ExternalAccounts() {
  const { user } = useAuth();
  return user && externalProviders.link.length > 0 ? <AccountLinks key={user.id} actorId={user.id} /> : null;
}

function AccountLinks({ actorId }: { actorId: string }) {
  const t = useScreenCopy();
  const { pathname, search, state } = useLocation();
  const list = useQuery({ queryKey: ["external-identities", actorId], queryFn: externalApi.listIdentities, retry: false });
  const [selected, setSelected] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<"last" | "connection" | null>(null);

  async function unlink() {
    if (!selected) return;
    setBusy(true);
    setError(null);
    try {
      await externalApi.unlink(selected);
      setSelected(null);
      await list.refetch();
    } catch (err) {
      setError(err instanceof ApiError && err.status === 409 ? "last" : "connection");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card className="mt-4 grid max-w-xl gap-3">
      <CardTitle>{t("Внешние аккаунты")}</CardTitle>
      {state?.externalDenied && <Alert tone="warn">{t("Внешняя авторизация отменена.")}</Alert>}
      {list.isPending && <LoadingBlock />}
      {list.isError && <Alert>{t("Не удалось загрузить внешние аккаунты.")} <Button size="sm" variant="ghost" onClick={() => void list.refetch()}>{t("Повторить")}</Button></Alert>}
      {list.isSuccess && (
        <>
          {list.data.length === 0 && <p className="text-sm text-muted">{t("Внешние аккаунты пока не привязаны.")}</p>}
          {list.data.length > 0 && <ul className="divide-y divide-line">
            {list.data.map(({ identity_id, provider }) => (
              <li key={identity_id} className="flex flex-wrap items-center justify-between gap-x-3 py-2">
                <span>{providerName(provider)}</span>
                <Button size="sm" variant="ghost" onClick={() => { setSelected(identity_id); setError(null); }}>{t("Отвязать")}</Button>
              </li>
            ))}
          </ul>}
          {externalProviders.link.map((provider) => <LinkExternalButton key={provider.id} provider={provider} next={pathname + search} />)}
        </>
      )}
      {selected && <ConfirmDialog open title={t("Отвязать внешний аккаунт?")} confirmLabel={t("Отвязать")} pending={busy}
        onConfirm={() => void unlink()} onClose={() => setSelected(null)}>
        <p>{t("Этот аккаунт перестанет использоваться для входа в IT Match.")}</p>
        {error && <Alert>{t(error === "last" ? "Сохраните хотя бы один способ входа." : "Не удалось отвязать аккаунт. Повторите запрос.")}</Alert>}
      </ConfirmDialog>}
    </Card>
  );
}
