// Вакансии для самостоятельного отклика: дополнение к приглашениям, по соответствию профилю.
import { useScreenCopy } from "../../../i18n/useScreenCopy";
import { useLocale } from "../../../i18n/LocaleProvider";
import { VacancyRecruiterContacts } from "../../commercial/VacancyRecruiterContacts";
import { commercialCopy } from "../../commercial/copy";
import { Briefcase, Building2, Flag, Send } from "lucide-react";
import { useState } from "react";
import { Link, useParams } from "react-router";
import { ApiError, errorMessage } from "../../../api/errors";
import type { BoardFilters, BoardVacancy, Grade, Specialization } from "../../../api/types";
import { useFormats } from "../../../i18n/useFormats";
import { options } from "../../../lib/format";
import { applicationTone } from "../../../lib/tones";
import { useDebounced } from "../../../lib/useDebounced";
import { requestedVacancy, vacancyPath, withNext } from "../../../lib/vacancyLink";
import { Alert } from "../../../ui/Alert";
import { PageHeader } from "../../../ui/AppShell";
import { Badge } from "../../../ui/Badge";
import { Button, buttonClasses } from "../../../ui/Button";
import { CursorListView } from "../../../ui/CursorListView";
import { Dialog } from "../../../ui/Dialog";
import { Field, Input, Select, Textarea } from "../../../ui/form";
import { EmptyState } from "../../../ui/EmptyState";
import { LoadingBlock } from "../../../ui/Spinner";
import { useToast } from "../../../ui/Toast";
import { MatchPanel } from "../../employer/catalog/MatchPanel";
import { ComplaintDialog } from "./ComplaintDialog";
import { useRespond, useVacancy, useVacancyBoard } from "./hooks";
import { Salary } from "../../../ui/Salary";

export function VacancyBoard() {
  const { vacancyId } = useParams<{ vacancyId: string }>();
  if (vacancyId && !requestedVacancy(vacancyPath(vacancyId))) return <UnavailableVacancy />;
  return <VacancyBoardContent key={vacancyId} vacancyId={vacancyId} />;
}

type VacancyActions = {
  onRespond: (vacancy: BoardVacancy) => void;
  onComplain: (vacancy: BoardVacancy) => void;
};

function VacancyBoardContent({ vacancyId }: { vacancyId?: string }) {
  const [responding, setResponding] = useState<BoardVacancy | null>(null);
  const [complaining, setComplaining] = useState<BoardVacancy | null>(null);
  return (
    <>
      {vacancyId ? (
        <VacancyDetail id={vacancyId} onRespond={setResponding} onComplain={setComplaining} />
      ) : (
        <VacancyList onRespond={setResponding} onComplain={setComplaining} />
      )}
      <RespondDialog key={`response:${responding?.id ?? "none"}`} vacancy={responding} onClose={() => setResponding(null)} />
      <ComplaintDialog key={`complaint:${complaining?.id ?? "none"}`} vacancy={complaining} onClose={() => setComplaining(null)} />
    </>
  );
}

function UnavailableVacancy() {
  const t = useScreenCopy();
  return (
    <EmptyState
      icon={<Briefcase className="size-5" aria-hidden />}
      title={t("Вакансия недоступна")}
      text={t("Проверьте ссылку или откройте другие вакансии. Возможно, компания завершила приём откликов.")}
      action={<Link to="/app/vacancies" className={buttonClasses("secondary")}>{t("Все вакансии")}</Link>}
    />
  );
}

function VacancyDetail({ id, onRespond, onComplain }: { id: string } & VacancyActions) {
  const t = useScreenCopy();
  const { locale } = useLocale();
  const query = useVacancy(id);
  if (query.error instanceof ApiError && query.error.status === 404) return <UnavailableVacancy />;
  return (
    <div className="max-w-3xl">
      <PageHeader title={t("Вакансия")}>
        <Link to="/app/vacancies" className={buttonClasses("secondary")}>{t("Все вакансии")}</Link>
      </PageHeader>
      {query.error ? (
        <div className="flex flex-col items-start gap-3">
          <Alert>{errorMessage(query.error)}</Alert>
          <Button variant="secondary" onClick={() => query.refetch()} loading={query.isFetching}>{t("Повторить")}</Button>
        </div>
      ) : query.data ? (
        <>
          <VacancyRow vacancy={query.data} onRespond={onRespond} onComplain={onComplain} showDescription />
          <VacancyRecruiterContacts key={id} vacancyId={id} locale={locale} />
        </>
      ) : <LoadingBlock />}
    </div>
  );
}

function VacancyList({ onRespond, onComplain }: VacancyActions) {
  const { labels } = useFormats();
  const t = useScreenCopy();
  const [filters, setFilters] = useState<BoardFilters>({});
  const [query, setQuery] = useState("");
  const q = useDebounced(query.trim(), 300) || undefined;
  const board = useVacancyBoard({ ...filters, q });
  const pick = <T extends string>(value: string) => (value || undefined) as T | undefined;

  return (
    <>
      <PageHeader
        title={t("Вакансии")}
        text={t("Не обязательно ждать приглашения: откликнитесь сами — компания сразу получит ваше имя и контакты. Вакансии отсортированы по соответствию вашему профилю.")}
      />
      <div className="mb-6 grid gap-4 sm:grid-cols-3">
        <Field label={t("Поиск по названию")}>
          <Input value={query} onChange={(e) => setQuery(e.target.value)} placeholder={t("Python, аналитик…")} />
        </Field>
        <Field label={t("Специализация")}>
          <Select
            placeholder={t("Любая")}
            options={options(labels.specialization)}
            value={filters.specialization ?? ""}
            onChange={(e) => setFilters((f) => ({ ...f, specialization: pick<Specialization>(e.target.value) }))}
          />
        </Field>
        <Field label={t("Грейд")}>
          <Select
            placeholder={t("Любой")}
            options={options(labels.grade)}
            value={filters.grade ?? ""}
            onChange={(e) => setFilters((f) => ({ ...f, grade: pick<Grade>(e.target.value) }))}
          />
        </Field>
      </div>
      <CursorListView
        query={board}
        className="grid gap-4 md:grid-cols-2"
        empty={{ icon: <Briefcase className="size-5" />, title: t("Вакансий не найдено"), text: t("Измените фильтры.") }}
      >
        {(v) => <VacancyRow key={v.id} vacancy={v} onRespond={onRespond} onComplain={onComplain} />}
      </CursorListView>
    </>
  );
}

type RowProps = { vacancy: BoardVacancy; showDescription?: boolean } & VacancyActions;

function VacancyRow({ vacancy: v, showDescription, onRespond, onComplain }: RowProps) {
  const { locale } = useLocale();
  const { labels } = useFormats();
  const t = useScreenCopy();
  const canTest = showDescription && (
    v.application_status === "sent" || v.application_status === "viewed" || v.application_status === "accepted"
  );
  return (
    <article className="flex flex-col gap-3 rounded-2xl border border-line bg-surface p-5">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0 flex-1">
          <h3 className="break-words font-semibold">{v.title}</h3>
          <p className="mt-1 flex items-center gap-1.5 text-sm text-muted">
            <Building2 className="size-3.5" aria-hidden />
            {v.company.name}
          </p>
        </div>
        {v.application_status && (
          <span className="shrink-0">
            <Badge tone={applicationTone[v.application_status]}>{labels.applicationStatus[v.application_status]}</Badge>
          </span>
        )}
      </div>
      <p className="text-lg font-semibold tabular"><Salary min={v.salary_min} max={v.salary_max} /></p>
      <p className="text-sm text-muted">
        {v.specialization && `${labels.specialization[v.specialization]} · `}
        {labels.grade[v.grade]} · {v.work_formats.map((format) => labels.workFormat[format]).join(", ")}
        {v.city && ` · ${v.city}`}
      </p>
      {showDescription && v.description && (
        <p className="whitespace-pre-wrap break-words text-sm leading-relaxed">{v.description}</p>
      )}
      <MatchPanel match={v.match} />
      {v.skills.length > 0 && <p className="text-xs text-muted">{v.skills.join(" · ")}</p>}
      {canTest && (
        <div className="flex flex-wrap items-center gap-3 rounded-xl bg-surface-2 p-3">
          <p className="max-w-sm text-sm text-muted">
            {t("Если ваш профиль открыт работодателям, компания увидит в отклике балл и подтверждённый грейд.")}
          </p>
          <Link to="/app/assessment" className={buttonClasses("secondary", "sm")}>{t("Пройти тест")}</Link>
        </div>
      )}
      <div className="flex flex-wrap items-center gap-2 border-t border-line pt-3">
        {!showDescription && <Link to={vacancyPath(v.id)} className={buttonClasses("secondary", "sm")}>{commercialCopy[locale].detailsContacts}</Link>}
        {!v.application_status && (
          <Button size="sm" onClick={() => onRespond(v)} disabled={Boolean(v.respond_blocked)} title={v.respond_blocked ?? undefined}>
            <Send className="size-3.5" aria-hidden />
            {t("Откликнуться")}
          </Button>
        )}
        {!v.application_status && v.respond_blocked && <p className="basis-full text-xs text-muted">{v.respond_blocked}</p>}
        <Button variant="ghost" size="sm" className="ml-auto" onClick={() => onComplain(v)}>
          <Flag className="size-3.5" aria-hidden />
          {t("Пожаловаться")}
        </Button>
      </div>
    </article>
  );
}

function RespondDialog({ vacancy, onClose }: { vacancy: BoardVacancy | null; onClose: () => void }) {
  const t = useScreenCopy();
  const respond = useRespond();
  const notify = useToast();
  const [message, setMessage] = useState("");
  const needsContacts = respond.error instanceof ApiError && respond.error.code === "contacts_required";
  return (
    <Dialog open={vacancy !== null} title={t("Отклик на вакансию")} onClose={onClose} busy={respond.isPending} mobileSheet>
      <p className="text-sm text-muted">
        {t("«{job}» в компании «{company}». Компания сразу получит ваше имя и контакты из профиля.", { job: vacancy?.title ?? "", company: vacancy?.company.name ?? "" })}
      </p>
      <Field label={t("Сопроводительное письмо (необязательно)")} className="mt-4">
        <Textarea rows={4} maxLength={2000} value={message} onChange={(e) => setMessage(e.target.value)} />
      </Field>
      {respond.error && (
        <div className="mt-4">
          <Alert>{errorMessage(respond.error)}</Alert>
        </div>
      )}
      <div className="mt-6 flex justify-end gap-3">
        <Button variant="ghost" onClick={onClose} disabled={respond.isPending}>
          {t("Отмена")}
        </Button>
        {needsContacts && vacancy ? (
          <Link to={withNext("/app", vacancyPath(vacancy.id))} className={buttonClasses()}>{t("Добавить контакты")}</Link>
        ) : (
          <Button
            loading={respond.isPending}
            onClick={() => vacancy && respond.mutate({ id: vacancy.id, message: message.trim() }, {
              onSuccess: () => {
                notify(t("Отклик отправлен"));
                onClose();
              },
            })}
          >
            {t("Откликнуться")}
          </Button>
        )}
      </div>
    </Dialog>
  );
}
