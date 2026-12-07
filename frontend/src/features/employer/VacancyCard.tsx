import { useScreenCopy } from "../../i18n/useScreenCopy";
import { CalendarClock, ClipboardList, Link2, MapPin, Pencil, Send, Trash2, XCircle } from "lucide-react";
import { motion } from "motion/react";
import { useRef, useState } from "react";
import type { Vacancy } from "../../api/types";
import { useFormats } from "../../i18n/useFormats";
import { daysLeft } from "../../lib/format";
import { vacancyTone } from "../../lib/tones";
import { vacancyPath } from "../../lib/vacancyLink";
import { Badge } from "../../ui/Badge";
import { Button, buttonClasses } from "../../ui/Button";
import { Field, Input } from "../../ui/form";
import { useToast } from "../../ui/Toast";
import { useAction } from "../../ui/useAction";
import { OnboardingActionError } from "../onboarding/OnboardingActionError";
import { useOnboardingAction } from "../onboarding/useOnboardingAction";
import { RENEW_SOON_DAYS, useCloseVacancy, usePublishVacancy } from "./hooks";
import { Salary } from "../../ui/Salary";

type Props = {
  vacancy: Vacancy;
  canPublish: boolean;
  onEdit: (v: Vacancy) => void;
  onDelete: (v: Vacancy) => void;
  onPreview: (v: Vacancy) => void;
};

/** Опубликованная вакансия, которую пора продлить (или уже истёкшая). */
const needsRenewal = (v: Vacancy): boolean => {
  const left = v.status === "active" ? daysLeft(v.expires_at) : null;
  return left !== null && left <= RENEW_SOON_DAYS;
};

/** Порядок в списке компании: сначала к продлению, затем живые, внизу закрытые и снятые. */
export const vacancyRank = (v: Vacancy): number =>
  needsRenewal(v) ? 0 : v.status === "closed" || v.status === "blocked" ? 2 : 1;

export function VacancyCard({ vacancy: v, canPublish, onEdit, onDelete, onPreview }: Props) {
  const { labels } = useFormats();
  const t = useScreenCopy();
  const run = useAction();
  const publish = usePublishVacancy();
  const close = useCloseVacancy();
  const editable = v.status !== "blocked";
  const left = v.status === "active" ? daysLeft(v.expires_at) : null;
  const renew = needsRenewal(v);
  const shareable = Boolean(v.id) && canPublish && v.status === "active" && left !== 0;
  const [manualShare, setManualShare] = useState(false);
  const copyButton = useRef<HTMLButtonElement>(null);
  const confirmation = useOnboardingAction("employer", "vacancy_link_copied");
  const notify = useToast();
  const shareUrl = shareable ? new URL(vacancyPath(v.id), window.location.origin).href : "";

  async function copyVacancyLink() {
    if (!shareUrl) return;
    try {
      await navigator.clipboard.writeText(shareUrl);
    } catch {
      setManualShare(true);
      return;
    }
    setManualShare(false);
    notify(t("Ссылка на вакансию скопирована"));
    confirmation.report(v.id);
  }

  return (
    <motion.article
      layout
      initial={{ opacity: 0, y: 8 }}
      animate={{ opacity: 1, y: 0 }}
      className="rounded-2xl border border-line bg-surface p-5 transition-colors hover:border-muted/40"
    >
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0 flex-1">
          <h3 className="flex items-center gap-2 text-lg font-semibold">
            {renew && (
              <span
                className="inline-flex size-6 shrink-0 items-center justify-center rounded-full bg-accent text-sm font-bold text-on-accent"
                title={t("Пора продлить")}
              >
                !<span className="sr-only">{t("Пора продлить:")}</span>
              </span>
            )}
            <span className="truncate">{v.title}</span>
          </h3>
          <p className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-sm text-muted">
            {v.specialization && <span>{labels.specialization[v.specialization]}</span>}
            <span>{labels.grade[v.grade]}</span>
            <span>{v.work_formats.map((format) => labels.workFormat[format]).join(", ")}</span>
            {v.city && (
              <span className="inline-flex items-center gap-1">
                <MapPin className="size-3.5" aria-hidden />
                {v.city}
              </span>
            )}
          </p>
        </div>
        <Badge tone={vacancyTone[v.status]}>{labels.vacancyStatus[v.status]}</Badge>
      </div>

      <p className="mt-4 text-xl font-semibold tabular"><Salary min={v.salary_min} max={v.salary_max} /></p>

      {v.skills.length > 0 && (
        <ul className="mt-4 flex flex-wrap gap-2" aria-label={t("Навыки")}>
          {v.skills.map((s) => (
            <li key={s.slug} className="rounded-full border border-line px-2.5 py-0.5 text-xs text-muted">
              {s.name}
            </li>
          ))}
        </ul>
      )}

      <div className="mt-5 flex flex-wrap items-center gap-2 border-t border-line pt-4">
        {left !== null && (
          <span
            className={`mr-auto inline-flex items-center gap-1.5 text-sm ${
              renew ? "rounded-full bg-warn/15 px-2.5 py-1 font-semibold text-warn" : "text-muted"
            }`}
          >
            <CalendarClock className="size-4" aria-hidden />
            {left > 0 ? t("Осталось дней: {days}", { days: left }) : t("Срок истёк — продлите или закройте")}
          </span>
        )}
        {v.status === "blocked" && <span className="mr-auto text-sm text-danger">{t("Заблокирована модератором")}</span>}
        <div className="ml-auto flex flex-wrap gap-2">
          {shareable && (
            <button type="button" ref={copyButton} className={buttonClasses("secondary", "sm")} onClick={copyVacancyLink}>
              <Link2 className="size-3.5" aria-hidden />
              {t("Скопировать ссылку")}
            </button>
          )}
          {v.specialization && (
            <Button variant="ghost" size="sm" onClick={() => onPreview(v)}>
              <ClipboardList className="size-3.5" aria-hidden />
              {t("Пример теста")}
            </Button>
          )}
          {editable && (
            <Button variant="secondary" size="sm" onClick={() => onEdit(v)}>
              <Pencil className="size-3.5" aria-hidden />
              {t("Изменить")}
            </Button>
          )}
          {editable && v.status !== "closed" && (
            <Button
              size="sm"
              onClick={() => run(publish, v.id, v.status === "active" ? t("Продлено на 14 дней") : t("Вакансия опубликована"))}
              loading={publish.isPending}
              disabled={!canPublish}
              title={canPublish ? undefined : t("Публикация доступна после одобрения компании")}
            >
              <Send className="size-3.5" aria-hidden />
              {v.status === "active" ? t("Продлить") : t("Опубликовать")}
            </Button>
          )}
          {v.status === "active" && (
            <Button variant="ghost" size="sm" onClick={() => run(close, v.id, t("Вакансия закрыта"))} loading={close.isPending}>
              <XCircle className="size-3.5" aria-hidden />
              {t("Закрыть")}
            </Button>
          )}
          {editable && (
            <Button variant="ghost" size="sm" onClick={() => onDelete(v)} aria-label={t("Удалить «{title}»", { title: v.title })}>
              <Trash2 className="size-3.5" aria-hidden />
            </Button>
          )}
        </div>
      </div>
      {shareable && manualShare && (
        <Field label={t("Ссылка на вакансию")} hint={t("Скопируйте ссылку вручную")} className="mt-4">
          <Input readOnly autoFocus value={shareUrl} onFocus={(event) => event.currentTarget.select()} />
        </Field>
      )}
      {shareable && confirmation.failed && (
        <div className="mt-3">
          <OnboardingActionError onRetry={() => {
            copyButton.current?.focus();
            confirmation.retry();
          }} />
        </div>
      )}
    </motion.article>
  );
}
