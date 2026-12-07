import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { Link, useLocation, useOutletContext, useParams } from "react-router";
import { candidateApi } from "../../../api/endpoints";
import { ApiError } from "../../../api/errors";
import { importApi, type ImportApplyIn, type ImportBatch, type ImportField } from "../../../api/imports";
import { useFormats } from "../../../i18n/useFormats";
import { useScreenCopy } from "../../../i18n/useScreenCopy";
import { randomKey, uuidPattern } from "../../../lib/ids";
import { requestedVacancy, withNext } from "../../../lib/vacancyLink";
import { Alert } from "../../../ui/Alert";
import { PageHeader } from "../../../ui/AppShell";
import { Button, buttonClasses } from "../../../ui/Button";
import { Card, CardTitle } from "../../../ui/Card";
import { LoadingBlock } from "../../../ui/Spinner";
import { BatchItem } from "./BatchItem";
import { currentGrant, keepSelections, newImportPath, sourceLabel, unknownOutcome, type MemoryFiles } from "./batch";
import type { ImportWorkspaceContext } from "./ImportWorkspace";

const fieldNames = {
  full_name: "Имя и фамилия", title: "Должность", about: "О себе", work_formats: "Формат работы", city: "Город",
  relocation: "Готовность к переезду", education: "Образование", salary_min: "Зарплата от", salary_max: "Зарплата до",
  skills: "Навыки", custom_skills: "Свои навыки", experience_years: "Стаж", roles: "Роли", soft_skills: "Софт-скиллы",
  "contacts.email": "Email для связи", "contacts.phone": "Телефон", "contacts.telegram": "Telegram", grade: "Грейд", specialization: "Специализация",
} as const satisfies Record<ImportField["field"], string>;

const isWorking = (batch: ImportBatch) => batch.items.some(({ state }) => state === "queued" || state === "running");
const inaccessible = (err: unknown) => err instanceof ApiError && [401, 403, 404].includes(err.status);

export default function BatchPage() {
  const { batchId = "" } = useParams();
  const t = useScreenCopy();
  const location = useLocation();
  const vacancy = requestedVacancy(new URLSearchParams(location.search).get("next"));
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => { heading.current?.focus(); }, [batchId]);

  return (
    <div className="mx-auto max-w-3xl">
      <PageHeader titleRef={heading} title={t("Пакет импорта")}>
        <Link to={withNext("/app", vacancy)} className={buttonClasses("secondary")}>{t("К профилю")}</Link>
      </PageHeader>
      {uuidPattern.test(batchId) ? <BatchContent key={batchId} batchId={batchId} vacancy={vacancy} /> : <Alert>{t("Пакет недоступен.")}</Alert>}
    </div>
  );
}

function BatchContent({ batchId, vacancy }: { batchId: string; vacancy: string | null }) {
  const t = useScreenCopy();
  const location = useLocation();
  const client = useQueryClient();
  const { files, actorId, onApplied } = useOutletContext<ImportWorkspaceContext>();
  const grant = currentGrant(location.state, actorId);
  const [batchFiles] = useState<MemoryFiles>(() => files.get(batchId) ?? new Map());
  const batch = useQuery({
    queryKey: ["import-batch", actorId, batchId],
    queryFn: ({ signal }) => importApi.get(batchId, signal),
    refetchOnMount: "always",
    refetchInterval: ({ state }) => state.data && isWorking(state.data) && !inaccessible(state.error) ? 1500 : false,
    retry: false,
  });
  const [choices, setChoices] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<"saved" | "conflict" | "changed" | "error" | null>(null);
  const pending = useRef<{ key: string; body: ImportApplyIn } | null>(null);
  const data = batch.data;
  const selections = data ? keepSelections(data, choices) : [];
  const createNext = withNext(newImportPath, vacancy);

  async function refresh() {
    const next = await batch.refetch();
    return next.isSuccess ? next.data : undefined;
  }

  async function apply(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy || !data || (!pending.current && !selections.length)) return;
    setNotice(null);
    setBusy(true);
    const command = pending.current ?? {
      key: randomKey(),
      body: { expected_profile_version: data.profile_version, expected_batch_version: data.batch_version, selections },
    };
    pending.current = command;
    try {
      const result = await importApi.apply(batchId, command.body, command.key);
      pending.current = null;
      setChoices({});
      setNotice("saved");
      void client.invalidateQueries({ queryKey: ["insights"] });
      await client.cancelQueries({ queryKey: ["profile"] });
      // A successful apply has already committed even if reading the profile now fails.
      try {
        const profile = await client.fetchQuery({ queryKey: ["profile"], queryFn: candidateApi.profile, staleTime: 0, retry: false });
        onApplied({ fields: result.changed_fields, profile });
      } catch {
        void client.invalidateQueries({ queryKey: ["profile"], refetchType: "none" });
      }
      await refresh();
    } catch (err) {
      if (!unknownOutcome(err)) pending.current = null;
      if (err instanceof ApiError && err.status === 409) {
        setNotice(err.context.currentBatchVersion || err.context.currentProfileVersion ? "changed" : "conflict");
        const latest = await refresh();
        if (latest) setChoices((current) => Object.fromEntries(keepSelections(latest, current).map(({ field, option_id }) => [field, option_id])));
      } else {
        setNotice("error");
      }
    } finally {
      setBusy(false);
    }
  }

  if ((batch.isPending || !batch.isFetchedAfterMount) && !batch.isError) return <LoadingBlock />;
  if (inaccessible(batch.error)) return <Alert>{t("Пакет недоступен.")}</Alert>;

  return (
    <div className="grid gap-4">
      {location.state?.externalDenied && <Alert tone="warn">{t("Внешняя авторизация отменена.")}</Alert>}
      {batch.isError && (
        <Alert>{t("Не удалось обновить пакет.")} <Button size="sm" variant="ghost" onClick={() => void refresh()}>{t("Повторить")}</Button></Alert>
      )}
      {data && (
        <>
          <Card>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <CardTitle>{t("Источники пакета")}</CardTitle>
              <Button size="sm" variant="ghost" loading={batch.isFetching} onClick={() => void refresh()}>{t("Обновить пакет")}</Button>
            </div>
            <ul className="mt-1 divide-y divide-line">
              {data.items.map((item, index) => (
                <BatchItem key={item.item_id} item={item} index={index} batchId={batchId} files={batchFiles}
                  rememberFile={(id, file) => { batchFiles.set(id, file); files.set(batchId, batchFiles); }}
                  refresh={refresh} next={location.pathname + location.search} createNext={createNext} actorId={actorId} grant={grant} mayUpload={!batch.isError} />
              ))}
            </ul>
          </Card>
          <Card className="grid gap-3">
            <CardTitle>{t("Данные для профиля")}</CardTitle>
            {notice && <Alert tone={notice === "saved" ? "info" : notice === "error" ? "danger" : "warn"}>
              {t(notice === "saved" ? "Выбранные данные сохранены в профиле."
                : notice === "changed" || notice === "conflict" ? "Профиль или пакет изменился. Проверьте оставшиеся варианты и примените их снова."
                : pending.current ? "Ответ сервера не получен. Повторите применение выбранных данных." : "Не удалось сохранить данные в профиле.")}
            </Alert>}
            {!data.fields.length && <p className="text-sm text-muted">{t(isWorking(data) ? "Данные появятся по мере обработки источников." : "Пока нет данных для применения.")}</p>}
            {(data.fields.length > 0 || pending.current) && (
              <form className="grid gap-4" onSubmit={(event) => void apply(event)}>
                {data.fields.map((field) => (
                  <FieldOptions key={field.field} field={field} items={data.items} disabled={busy || Boolean(pending.current) || batch.isError}
                    value={selections.find((selection) => selection.field === field.field)?.option_id ?? ""}
                    onChange={(option) => setChoices((current) => ({ ...current, [field.field]: option }))} />
                ))}
                <Button type="submit" loading={busy} className="justify-self-start" disabled={!pending.current && (!selections.length || batch.isError)}>
                  {t(pending.current ? "Повторить применение" : "Применить выбранное")}
                </Button>
              </form>
            )}
          </Card>
          <Link to={createNext} className={buttonClasses("secondary", "md", "justify-self-start")}>{t("Новый пакет")}</Link>
        </>
      )}
    </div>
  );
}

function FieldOptions({ field, items, value, disabled, onChange }: {
  field: ImportField;
  items: ImportBatch["items"];
  value: string;
  disabled: boolean;
  onChange: (option: string) => void;
}) {
  const t = useScreenCopy();
  const { labels, formatDateTime } = useFormats();
  function display(raw: ImportField["current_value"]) {
    if (raw == null || raw === "" || (Array.isArray(raw) && !raw.length)) return t("Не указано");
    if (typeof raw === "boolean") return t(raw ? "Да" : "Нет");
    if (Array.isArray(raw)) return raw.map((part) => field.field === "work_formats" ? labels.workFormat[part as keyof typeof labels.workFormat] ?? part : part).join(", ");
    if (field.field === "grade" || field.field === "specialization" || field.field === "education") {
      const dictionary: Record<string, string> = labels[field.field];
      return dictionary[String(raw)] ?? String(raw);
    }
    return String(raw);
  }
  return (
    <fieldset className="min-w-0 border-t border-line pt-2" disabled={disabled || field.locked}>
      <legend className="pr-2 font-semibold">{t(fieldNames[field.field])}</legend>
      <p className="mb-2 break-words text-sm text-muted">{t("В профиле: {value}", { value: display(field.current_value) })}</p>
      {field.locked ? <p className="text-sm text-muted">{t("Подтверждённое поле")}</p> : (
        <div className="grid gap-1">
          <label className="flex min-h-10 min-w-0 items-center gap-3 rounded-lg p-2 text-sm hover:bg-surface-2">
            <input type="radio" name={field.field} checked={value === ""} onChange={() => onChange("")} />{t("Оставить текущее значение")}
          </label>
          {field.variants.map((option) => {
            const position = items.findIndex((item) => item.item_id === option.item_id);
            const item = items[position];
            return (
              <label key={option.option_id} className="flex min-w-0 items-start gap-3 rounded-lg border border-line p-2 text-sm hover:bg-surface-2">
                <input className="mt-1" type="radio" name={field.field} checked={value === option.option_id} onChange={() => onChange(option.option_id)} />
                <span className="min-w-0 break-words">
                  {display(option.value)}
                  <span className="mt-1 block text-xs text-muted">{item && `${position + 1}. ${item.label || sourceLabel(item.kind, t)} · `}{formatDateTime(option.source_updated_at ?? option.imported_at)}</span>
                </span>
              </label>
            );
          })}
        </div>
      )}
    </fieldset>
  );
}
