import { useEffect, useRef, useState } from "react";
import { Link } from "react-router";
import { ApiError } from "../../../api/errors";
import { importApi, type ImportBatch, type ImportGrant, type ImportItem } from "../../../api/imports";
import { useScreenCopy } from "../../../i18n/useScreenCopy";
import { fspEnabled } from "../../../lib/deployment";
import { randomKey } from "../../../lib/ids";
import { Alert } from "../../../ui/Alert";
import { Button, buttonClasses } from "../../../ui/Button";
import { Field, Input } from "../../../ui/form";
import { AuthorizeButton, LinkExternalButton } from "../../auth/ExternalActions";
import { externalProviders } from "../../auth/externalFlow";
import { sourceLabel, unknownOutcome, validFile, type MemoryFiles } from "./batch";

const states = {
  awaiting_upload: "Ожидает файл", queued: "В очереди", running: "Обработка", succeeded: "Готово",
  failed: "Ошибка обработки", unavailable: "Источник недоступен",
} as const;
const phases = { waiting: "Ожидание", reading: "Чтение", parsing: "Разбор", saving: "Сохранение", finished: "Завершено" } as const;
const sourceErrors = {
  unavailable: "Источник временно недоступен", invalid_file: "Не удалось прочитать файл", consent_required: "Требуется согласие на импорт",
  consent_revoked: "Согласие на импорт отозвано", not_linked: "Требуется привязка аккаунта", upstream_unavailable: "Провайдер временно недоступен",
  rate_limited: "Провайдер ограничил частоту запросов", processing_failed: "Не удалось обработать источник",
} as const;

type Props = {
  batchId: string;
  item: ImportItem;
  index: number;
  files: MemoryFiles;
  rememberFile: (id: string, entry: { file: File; attempt: string; started: true }) => void;
  refresh: () => Promise<ImportBatch | undefined>;
  next: string;
  createNext: string;
  actorId: string;
  grant?: ImportGrant;
  mayUpload: boolean;
};

export function BatchItem({ batchId, item, index, files, rememberFile, refresh, next, createNext, actorId, grant, mayUpload }: Props) {
  const t = useScreenCopy();
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<"file" | "upload" | "sync" | "retry" | "conflict" | "grant" | null>(null);
  const [localGranted, setLocalGranted] = useState(false);
  const [chosen, setChosen] = useState<{ file: File; attempt: string } | null>(null);
  const pendingRetry = useRef<{ key: string; body: { expected_attempt_id: string } } | null>(null);
  const { item_id: itemId, attempt_id: attempt, kind, state, next_action: action } = item;
  const memory = files.get(itemId);
  const file = chosen?.attempt === attempt ? chosen.file : memory?.attempt === attempt ? memory.file : undefined;
  const hasFile = kind === "file" && state === "awaiting_upload";

  useEffect(() => {
    if (!mayUpload) return;
    const saved = files.get(itemId);
    if (!saved) return;
    if (!hasFile || saved.attempt !== attempt) {
      files.delete(itemId);
      return;
    }
    if (saved.started) return;
    saved.started = true;
    void upload(saved.file);
  });

  async function upload(selected: File, recheck = false) {
    setBusy(true);
    setProblem(null);
    try {
      if (recheck) {
        const current = await refresh();
        if (!current) { setProblem("sync"); return; }
        if (!awaitsSameAttempt(current)) { files.delete(itemId); setChosen(null); return; }
      }
      try {
        await importApi.upload(batchId, itemId, attempt, selected);
        files.delete(itemId);
        setChosen(null);
      } catch (err) {
        const current = await refresh();
        if (!current) { setProblem("sync"); return; }
        if (awaitsSameAttempt(current)) {
          setProblem(err instanceof ApiError && err.status === 409 ? "conflict" : "upload");
        } else {
          files.delete(itemId);
          setChosen(null);
          if (err instanceof ApiError && err.status === 409) setProblem("conflict");
        }
        return;
      }
      if (!await refresh()) setProblem("sync");
    } finally {
      setBusy(false);
    }
  }

  function awaitsSameAttempt(batch: ImportBatch) {
    return batch.items.some((candidate) => candidate.item_id === itemId
      && candidate.attempt_id === attempt && candidate.state === "awaiting_upload");
  }

  async function retry() {
    setBusy(true);
    setProblem(null);
    const command = pendingRetry.current ?? { key: randomKey(), body: { expected_attempt_id: attempt } };
    pendingRetry.current = command;
    try {
      await importApi.retry(batchId, itemId, command.body, command.key);
      pendingRetry.current = null;
      setLocalGranted(false);
    } catch (err) {
      if (!unknownOutcome(err)) pendingRetry.current = null;
      setProblem(err instanceof ApiError && err.status === 409 ? "conflict" : "retry");
    } finally {
      if (!pendingRetry.current && !await refresh()) setProblem("sync");
      setBusy(false);
    }
  }

  async function giveLocalConsent(source: "file" | "fsp") {
    setBusy(true);
    setProblem(null);
    try {
      await importApi.grantLocal({ provider: source });
      setLocalGranted(true);
    } catch {
      setProblem("grant");
    } finally {
      setBusy(false);
    }
  }

  const provider = externalProviders.import_profile.find(({ id }) => id === kind);
  const linkProvider = externalProviders.link.find(({ id }) => id === kind);
  const isLocal = kind === "file" || kind === "fsp";
  const handoff = grant?.provider === kind && provider ? grant : undefined;
  const authorized = isLocal ? localGranted : Boolean(handoff && item.consent_id);
  const firstGrant = !isLocal && !item.consent_id;
  const working = state === "running" || state === "queued";
  const name = item.label || sourceLabel(kind, t);
  const caption = `${index + 1}. ${name}`;
  const canRetry = action === "retry" || (action === "authorize" && (authorized || (!firstGrant && !isLocal)));

  return (
    <li className="grid min-w-0 gap-2 py-4">
      <div className="flex flex-wrap items-start justify-between gap-x-4 gap-y-1">
        <h3 className="min-w-0 break-all font-medium">{caption}</h3>
        <span role="status" className="text-sm text-muted">{t(states[state])}</span>
      </div>
      {working && (
        <div className="grid gap-1 text-sm text-muted">
          <span>{t(phases[item.phase])}{item.total != null && ` · ${item.done} / ${item.total}`}</span>
          {item.total !== 0 && <progress className="h-2 w-full accent-accent" aria-label={caption}
            max={item.total ?? undefined} value={item.total == null ? undefined : item.done} />}
        </div>
      )}
      {item.error && <p className="text-sm text-danger">{t(sourceErrors[item.error.code])}</p>}
      {problem && <Alert>{t(problem === "file" ? "Выберите непустой PDF или DOCX размером до 5 МиБ."
        : problem === "conflict" ? "Источник изменился. Проверьте его состояние."
        : problem === "sync" ? "Не удалось проверить состояние источника. Обновите пакет."
        : problem === "retry" ? "Не удалось запустить новую попытку. Повторите запрос."
        : problem === "grant" ? "Не удалось сохранить согласие. Попробуйте ещё раз."
        : "Файл не загружен. Проверьте его и повторите отправку.")}</Alert>}
      {hasFile && (
        <div className="grid gap-2 justify-items-start">
          <Field label={t("Выберите файл для источника {number}", { number: index + 1 })}>
            <Input className="min-w-0" type="file" accept=".pdf,.docx" disabled={busy} onChange={(event) => {
              const selected = event.currentTarget.files?.[0];
              event.currentTarget.value = "";
              if (!selected) return;
              if (!validFile(selected)) { setProblem("file"); return; }
              rememberFile(itemId, { file: selected, attempt, started: true });
              setChosen({ file: selected, attempt });
              setProblem(null);
            }} />
          </Field>
          {file && <p className="min-w-0 break-all text-sm text-muted">{file.name}</p>}
          <Button variant="secondary" size="sm" loading={busy} disabled={!file} onClick={() => { if (file) void upload(file, true); }}>
            {t("Загрузить файл")}
          </Button>
        </div>
      )}
      {action === "authorize" && !pendingRetry.current && (
        <div className="grid gap-2 justify-items-start">
          {isLocal && !localGranted && item.error?.code !== "not_linked" && <Button variant="secondary" size="sm" loading={busy}
            onClick={() => void giveLocalConsent(kind)}>{t("Дать согласие на импорт")}</Button>}
          {kind === "fsp" && fspEnabled && item.error?.code === "not_linked" && <Link to="/app/fsp" className={buttonClasses("secondary", "sm")}>{t("Привязать ФСП")}</Link>}
          {linkProvider && item.error?.code === "not_linked" && <LinkExternalButton provider={linkProvider} next={next} />}
          {provider && !handoff && (
            <>
              {firstGrant && <p className="text-sm text-muted">{t("После первого согласия создайте новый пакет для этого источника. Текущий пакет и его результаты сохранятся.")}</p>}
              <AuthorizeButton provider={provider} purpose="import_profile" next={next} />
            </>
          )}
          {firstGrant && handoff && (
            <><p className="text-sm text-muted">{t("Создайте новый пакет для этого источника. Текущий пакет и его результаты сохранятся.")}</p>
              <Link to={createNext} state={{ importGrant: handoff, actorId }} className={buttonClasses("secondary", "sm")}>{t("К созданию пакета")}</Link></>
          )}
        </div>
      )}
      {(canRetry || pendingRetry.current) && <Button className="justify-self-start" size="sm" variant="secondary" loading={busy} onClick={() => void retry()}>
        {t(pendingRetry.current ? "Повторить запрос" : action === "authorize" && !authorized ? "Повторить после согласия" : "Повторить")}
      </Button>}
    </li>
  );
}
