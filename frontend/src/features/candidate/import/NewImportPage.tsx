import { useQuery } from "@tanstack/react-query";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { Link, useLocation, useNavigate, useOutletContext } from "react-router";
import { importApi, type ImportBatch, type ImportBatchIn, type ImportCapability } from "../../../api/imports";
import { useScreenCopy } from "../../../i18n/useScreenCopy";
import { fspEnabled } from "../../../lib/deployment";
import { randomKey, randomUuid } from "../../../lib/ids";
import { requestedVacancy, withNext } from "../../../lib/vacancyLink";
import { Alert } from "../../../ui/Alert";
import { PageHeader } from "../../../ui/AppShell";
import { Button, buttonClasses } from "../../../ui/Button";
import { Card, CardTitle } from "../../../ui/Card";
import { Field, Input } from "../../../ui/form";
import { LoadingBlock } from "../../../ui/Spinner";
import { AuthorizeButton, LinkExternalButton } from "../../auth/ExternalActions";
import { externalProviders } from "../../auth/externalFlow";
import { batchPath, currentGrant, maxUploadBytes, sourceLabel, unknownOutcome, validFile } from "./batch";
import type { ImportWorkspaceContext } from "./ImportWorkspace";
import { ImportPermissions } from "./ImportPermissions";

type LocalSource = "file" | "fsp";
type FileEntry = { id: string; file: File };
const maxItems = 32;
const enabledLocal = (cap?: ImportCapability) => Boolean(cap?.available || cap?.reason === "consent_required");
const sourceReason = {
  available: "Доступен",
  service_unavailable: "Источник временно недоступен",
  not_linked: "Требуется привязка аккаунта",
  consent_required: "Требуется согласие на импорт",
  integration_disabled: "Подключение отключено",
  provider_access_unconfirmed: "Доступ к источнику не подтверждён",
} as const;

export default function NewImportPage() {
  const t = useScreenCopy();
  const navigate = useNavigate();
  const location = useLocation();
  const { actorId, files } = useOutletContext<ImportWorkspaceContext>();
  const vacancy = requestedVacancy(new URLSearchParams(location.search).get("next"));
  const grant = currentGrant(location.state, actorId);
  const capabilities = useQuery({ queryKey: ["import-capabilities", actorId], queryFn: importApi.capabilities });
  const sources = capabilities.data?.sources.filter(({ kind }) => kind !== "fsp" || fspEnabled) ?? [];
  const fileSource = sources.find(({ kind }) => kind === "file");
  const formats = fileSource?.formats?.length ? fileSource.formats : ["pdf", "docx"];
  const fspSource = sources.find(({ kind }) => kind === "fsp");
  const externalSource = sources.find(({ kind }) => kind === grant?.provider && externalProviders.import_profile.some(({ id }) => id === kind));
  const externalSelected = Boolean(grant && externalSource && (externalSource.available || externalSource.action === "authorize"));
  const [entries, setEntries] = useState<FileEntry[]>([]);
  const [includeFsp, setIncludeFsp] = useState(false);
  const [includeExternal, setIncludeExternal] = useState(true);
  const [consent, setConsent] = useState(false);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<"files" | "limit" | "request" | null>(null);
  const pending = useRef<{ key: string; body: ImportBatchIn; files: FileEntry[] } | null>(null);
  const locallyGranted = useRef<Partial<Record<LocalSource, string>>>({});
  const alive = useRef(true);
  const heading = useRef<HTMLHeadingElement>(null);
  const externalIncluded = externalSelected && includeExternal;
  const count = entries.length + Number(includeFsp) + Number(externalIncluded);
  const localSources = [entries.length ? fileSource : undefined, includeFsp ? fspSource : undefined];
  const needsLocalConsent = localSources.some((cap) => cap?.reason === "consent_required");

  useEffect(() => {
    alive.current = true;
    heading.current?.focus();
    return () => { alive.current = false; };
  }, []);

  async function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    setBusy(true);
    setProblem(null);
    try {
      if (!pending.current) {
        if (!count || count > maxItems || (needsLocalConsent && !consent)) return;
        for (const cap of localSources) {
          const kind = cap?.kind;
          if ((kind === "file" || kind === "fsp") && cap?.reason === "consent_required" && !locallyGranted.current[kind]) {
            locallyGranted.current[kind] = (await importApi.grantLocal({ provider: kind })).grant_id;
          }
        }
        const items: ImportBatchIn["items"] = entries.map(({ id }) => ({ item_id: id, kind: "file", consent_id: locallyGranted.current.file }));
        if (includeFsp) items.push({ item_id: randomUuid(), kind: "fsp", consent_id: locallyGranted.current.fsp });
        if (externalIncluded && externalSource && grant) items.push({ item_id: randomUuid(), kind: externalSource.kind, consent_id: grant.grant_id });
        pending.current = { key: randomKey(), body: { items }, files: entries };
      }
      const command = pending.current;
      const batch = await importApi.create(command.body, command.key);
      rememberFiles(batch, command.files);
      pending.current = null;
      if (alive.current) navigate(withNext(batchPath(batch.batch_id), vacancy), { replace: true });
    } catch (err) {
      if (!unknownOutcome(err)) pending.current = null;
      setProblem("request");
    } finally {
      setBusy(false);
    }
  }

  function rememberFiles(batch: ImportBatch, selected: FileEntry[]) {
    const byId = new Map(selected.map(({ id, file }) => [id, file]));
    const local = new Map();
    for (const item of batch.items) {
      const file = byId.get(item.item_id);
      if (file && item.state === "awaiting_upload") local.set(item.item_id, { file, attempt: item.attempt_id });
    }
    if (local.size) files.set(batch.batch_id, local);
  }

  return (
    <div className="mx-auto max-w-3xl">
      <PageHeader titleRef={heading} title={t("Пакетный импорт")} text={t("Добавьте источники и выберите, какие данные сохранить в профиле.")}>
        <Link className={buttonClasses("secondary")} to={withNext("/app", vacancy)}>{t("К профилю")}</Link>
      </PageHeader>
      {location.state?.externalDenied && <div className="mb-4"><Alert tone="warn">{t("Внешняя авторизация отменена.")}</Alert></div>}
      {capabilities.isPending && <LoadingBlock />}
      {capabilities.isError && <Alert>{t("Не удалось загрузить источники импорта.")} <Button size="sm" variant="ghost" onClick={() => void capabilities.refetch()}>{t("Повторить")}</Button></Alert>}
      {capabilities.data && !capabilities.isError && (
        <div className="grid gap-4">
          <Card>
            <form onSubmit={(event) => void create(event)} className="grid gap-4">
              <fieldset disabled={busy || Boolean(pending.current)} className="grid min-w-0 gap-4">
                <legend className="mb-3 font-semibold">{t("Источники пакета")}</legend>
                {enabledLocal(fileSource) && (
                  <Field label={t("Файлы резюме")} hint={t("PDF или DOCX, до 5 МиБ на файл.")}>
                    <Input className="min-w-0" type="file" multiple accept={formats.map((ext) => `.${ext}`).join(",")}
                      onChange={(event) => {
                        const selection = Array.from(event.currentTarget.files ?? []);
                        event.currentTarget.value = "";
                        if (selection.some((file) => !validFile(file, fileSource?.max_bytes ?? maxUploadBytes, formats))) return setProblem("files");
                        if (count + selection.length > maxItems) return setProblem("limit");
                        setEntries((current) => [...current, ...selection.map((file) => ({ id: randomUuid(), file }))]);
                        setProblem(null);
                      }} />
                  </Field>
                )}
                {entries.length > 0 && <ul className="divide-y divide-line rounded-xl border border-line px-3">
                  {entries.map(({ id, file }, index) => (
                    <li key={id} className="flex flex-wrap items-center justify-between gap-x-3 py-1">
                      <span className="min-w-0 break-all text-sm">{index + 1}. {file.name}</span>
                      <Button size="sm" variant="ghost" aria-label={t("Убрать файл {number}", { number: index + 1 })}
                        onClick={() => setEntries((current) => current.filter((entry) => entry.id !== id))}>{t("Убрать")}</Button>
                    </li>
                  ))}
                </ul>}
                {enabledLocal(fspSource) && (
                  <label className="flex items-start gap-3 text-sm"><input type="checkbox" checked={includeFsp} onChange={(event) => setIncludeFsp(event.target.checked)} />{t("Добавить анкету ФСП")}</label>
                )}
                {externalSelected && externalSource && (
                  <label className="flex items-start gap-3 text-sm"><input type="checkbox" checked={includeExternal} onChange={(event) => setIncludeExternal(event.target.checked)} />{t("Добавить {provider}", { provider: sourceLabel(externalSource.kind, t) })}</label>
                )}
                {needsLocalConsent && (
                  <label className="flex items-start gap-3 text-sm"><input type="checkbox" checked={consent} onChange={(event) => setConsent(event.target.checked)} />{t("Разрешаю IT Match прочитать данные из выбранных источников для заполнения профиля.")}</label>
                )}
              </fieldset>
              {(problem || count > maxItems) && <Alert>{t(problem === "files" ? "Выберите непустой PDF или DOCX размером до 5 МиБ." : problem === "limit" || count > maxItems ? "В одном пакете может быть до 32 источников." : pending.current ? "Ответ сервера не получен. Повторите отправку этого пакета." : "Не удалось создать пакет. Проверьте доступность источников и повторите.")}</Alert>}
              <Button type="submit" className="justify-self-start" loading={busy} disabled={pending.current === null && (!count || count > maxItems || (needsLocalConsent && !consent))}>
                {t(pending.current ? "Повторить отправку" : "Создать пакет")}
              </Button>
            </form>
          </Card>
          {sources.some((source) => !enabledLocal(source) || (source.kind !== "file" && source.kind !== "fsp")) && (
            <Card className="grid gap-3">
              <CardTitle>{t("Другие источники")}</CardTitle>
              <ul className="grid divide-y divide-line">
                {sources.filter((source) => (source.kind !== "file" && source.kind !== "fsp") || !enabledLocal(source)).map((source) => {
                  const provider = externalProviders.import_profile.find(({ id }) => id === source.kind);
                  const link = externalProviders.link.find(({ id }) => id === source.kind);
                  const next = location.pathname + location.search;
                  return (
                    <li key={source.kind} className="grid gap-2 py-3">
                      <div><p className="font-medium">{sourceLabel(source.kind, t)}</p><p className="text-sm text-muted">{t(sourceReason[source.reason])}</p></div>
                      {source.kind === "fsp" && source.action === "link_fsp" && <Link className={buttonClasses("secondary", "sm", "justify-self-start")} to="/app/fsp">{t("Привязать ФСП")}</Link>}
                      {provider && source.kind !== externalSource?.kind && (source.action === "authorize" || source.available) && (
                        <div className="grid gap-2 justify-items-start">
                          <p className="text-sm text-muted">{t("После согласия вы вернётесь к созданию пакета. Локальные файлы нужно выбрать заново.")}</p>
                          {!busy && !pending.current && <AuthorizeButton purpose="import_profile" provider={provider} next={next} />}
                        </div>
                      )}
                      {link && source.reason === "not_linked" && !busy && !pending.current && <LinkExternalButton provider={link} next={next} />}
                    </li>
                  );
                })}
              </ul>
            </Card>
          )}
          <ImportPermissions actorId={actorId} />
        </div>
      )}
    </div>
  );
}
