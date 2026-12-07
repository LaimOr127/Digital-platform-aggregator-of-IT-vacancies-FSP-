import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { importApi } from "../../../api/imports";
import { useScreenCopy } from "../../../i18n/useScreenCopy";
import { Alert } from "../../../ui/Alert";
import { Button } from "../../../ui/Button";
import { Card } from "../../../ui/Card";
import { ConfirmDialog } from "../../../ui/ConfirmDialog";
import { LoadingBlock } from "../../../ui/Spinner";
import { providerName } from "../../auth/externalFlow";

export function ImportPermissions({ actorId }: { actorId: string }) {
  const t = useScreenCopy();
  const [open, setOpen] = useState(false);
  const list = useQuery({ queryKey: ["import-grants", actorId], queryFn: importApi.listGrants, enabled: open, retry: false, staleTime: 0 });
  const [selected, setSelected] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(false);

  async function revoke() {
    if (!selected) return;
    setBusy(true);
    setError(false);
    try {
      await importApi.revokeGrant(selected);
      setSelected(null);
      await list.refetch();
    } catch {
      setError(true);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card>
      <details onToggle={(event) => setOpen(event.currentTarget.open)}>
        <summary className="cursor-pointer font-semibold">{t("Разрешения на импорт")}</summary>
        <div className="mt-3">
          {open && list.isPending && <LoadingBlock />}
          {list.isError && <Alert>{t("Не удалось загрузить разрешения на импорт.")} <Button size="sm" variant="ghost" onClick={() => void list.refetch()}>{t("Повторить")}</Button></Alert>}
          {list.data?.length === 0 && <p className="text-sm text-muted">{t("Действующих разрешений нет.")}</p>}
          {list.data && list.data.length > 0 && <ul className="divide-y divide-line">
            {list.data.map(({ grant_id, provider }) => (
              <li key={grant_id} className="flex flex-wrap items-center justify-between gap-x-3 py-1">
                <span>{provider === "file" ? t("Файл") : provider === "fsp" ? t("ФСП") : providerName(provider)}</span>
                <Button size="sm" variant="ghost" onClick={() => { setError(false); setSelected(grant_id); }}>{t("Отозвать согласие")}</Button>
              </li>
            ))}
          </ul>}
        </div>
      </details>
      {selected && <ConfirmDialog open title={t("Отозвать согласие на импорт?")} confirmLabel={t("Отозвать согласие")} pending={busy}
        onConfirm={() => void revoke()} onClose={() => setSelected(null)}>
        <p>{t("Сохранённые данные профиля останутся доступны.")}</p>
        {error && <Alert>{t("Не удалось отозвать согласие. Повторите запрос.")}</Alert>}
      </ConfirmDialog>}
    </Card>
  );
}
