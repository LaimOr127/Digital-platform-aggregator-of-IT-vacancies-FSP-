// Приглашения от компаний и мои отклики: условия, компания, способ связи, статусы.
import { useScreenCopy } from "../../../i18n/useScreenCopy";
import { Building2, Check, Inbox, Undo2, X } from "lucide-react";
import { useRef, useState } from "react";
import { Link } from "react-router";
import type { Application, ApplicationDirection } from "../../../api/types";
import { useFormats } from "../../../i18n/useFormats";
import { daysLeft } from "../../../lib/format";
import { applicationTone } from "../../../lib/tones";
import { PageHeader } from "../../../ui/AppShell";
import { Badge } from "../../../ui/Badge";
import { Button, buttonClasses } from "../../../ui/Button";
import { ConfirmDialog } from "../../../ui/ConfirmDialog";
import { CursorListView } from "../../../ui/CursorListView";
import { useAction } from "../../../ui/useAction";
import { OnboardingActionError } from "../../onboarding/OnboardingActionError";
import { useOnboardingAction } from "../../onboarding/useOnboardingAction";
import { useAcceptInvitation, useDeclineInvitation, useMyApplications, useWithdrawResponse } from "./hooks";
import { ExpandableText } from "../../../ui/ExpandableText";
import { Salary } from "../../../ui/Salary";

const HEADERS = {
  invitation: {
    title: "Приглашения",
    text: "Компании приходят к вам сами — с описанием предложения и зарплатной вилкой. Имя и контакты они увидят, только если вы примете приглашение.",
  },
  response: {
    title: "Мои отклики",
    text: "Отклики на вакансии и их статусы. Отклик сразу передаёт компании ваши контакты.",
  },
} as const satisfies Record<ApplicationDirection, { title: string; text: string }>;

/** Приглашения и мои отклики — отдельные подвкладки раздела «Поиск работы». */
export function ApplicationsInbox({ direction: tab }: { direction: ApplicationDirection }) {
  const t = useScreenCopy();
  const [accepting, setAccepting] = useState<Application | null>(null);
  const list = useMyApplications(tab);
  const accept = useAcceptInvitation();
  const decline = useDeclineInvitation();
  const withdraw = useWithdrawResponse();
  const run = useAction();

  return (
    <>
      <PageHeader title={t(HEADERS[tab].title)} text={t(HEADERS[tab].text)}>
        {tab === "response" && <Link to="/app/assessment" className={buttonClasses("secondary")}>{t("Пройти тест")}</Link>}
      </PageHeader>
      <CursorListView
        query={list}
        empty={{
          icon: <Inbox className="size-5" />,
          title: tab === "invitation" ? t("Приглашений пока нет") : t("Откликов пока нет"),
          text:
            tab === "invitation"
              ? t("Пройдите тест в разделе «Профиль → Грейд» — так работодатели найдут вас в своей категории.")
              : t("Откликнитесь на вакансию в разделе «Поиск работы → Вакансии», если не хотите ждать приглашения."),
        }}
      >
        {(item) => (
          <Row
            key={item.id}
            item={item}
            onAccept={() => setAccepting(item)}
            onDecline={() => run(decline, { id: item.id, reason: "" }, t("Приглашение отклонено"))}
            onWithdraw={() => run(withdraw, item.id, t("Отклик отозван"))}
          />
        )}
      </CursorListView>
      <ConfirmDialog
        open={accepting !== null}
        title={t("Принять приглашение?")}
        confirmLabel={t("Принять и передать контакты")}
        tone="primary"
        pending={accept.isPending}
        onClose={() => setAccepting(null)}
        onConfirm={() => accepting && run(accept, accepting.id, t("Приглашение принято — компания свяжется с вами"), () => setAccepting(null))}
      >
        {t("Компания «{name}» получит ваше имя и контакты из профиля.", { name: accepting?.company.name ?? "" })}
      </ConfirmDialog>
    </>
  );
}

type RowProps = { item: Application; onAccept: () => void; onDecline: () => void; onWithdraw: () => void };

function Row({ item, onAccept, onDecline, onWithdraw }: RowProps) {
  const { labels, formatDate } = useFormats();
  const t = useScreenCopy();
  const open = item.status === "sent" || item.status === "viewed";
  const left = open ? daysLeft(item.expires_at) : null;
  const hasAnswer = item.direction === "response" && (
    (item.status === "accepted" && (item.responded_at || item.contact_method)) ||
    (item.status === "declined" && (item.responded_at || item.decline_reason))
  );
  return (
    <article className="rounded-2xl border border-line bg-surface p-5">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0 flex-1">
          <h3 className="break-words font-semibold">{item.title}</h3>
          <p className="mt-1 flex items-center gap-1.5 text-sm text-muted">
            <Building2 className="size-3.5" aria-hidden />
            {item.company.name}
            {item.company.industry && ` · ${item.company.industry}`}
          </p>
        </div>
        <span className="shrink-0">
          <Badge tone={hasAnswer ? "neutral" : applicationTone[item.status]}>
            {hasAnswer ? t("Ответ получен") : labels.applicationStatus[item.status]}
          </Badge>
        </span>
      </div>
      <p className="mt-3 text-lg font-semibold tabular"><Salary min={item.salary_min} max={item.salary_max} /></p>
      <p className="mt-1 text-sm text-muted">
        {labels.grade[item.grade]} · {labels.workFormat[item.work_format]}
        {item.city && ` · ${item.city}`} · {formatDate(item.created_at)}
        {left !== null && t(" · на ответ осталось дней: {days}", { days: left })}
      </p>
      {item.description && <p className="mt-3 whitespace-pre-line text-sm leading-relaxed">{item.description}</p>}
      {item.company.description && (
        <ExpandableText className="mt-2 text-sm" label={t("О компании")} text={item.company.description} />
      )}
      {item.direction === "invitation" && item.contact_method && (
        <p className="mt-3 rounded-xl border border-accent/30 bg-accent/5 px-4 py-3 text-sm">
          <span className="text-muted">{t("Как связаться:") + " "}</span>
          <span className="font-medium">{item.contact_method}</span>
        </p>
      )}
      {item.direction === "response" && item.message && (
        <p className="mt-2 text-sm text-muted">{t("Ваше письмо:") + " "}{item.message}</p>
      )}
      {item.direction === "invitation" && item.decline_reason && (
        <p className="mt-2 text-sm text-muted">{t("Причина отказа:") + " "}{item.decline_reason}</p>
      )}
      {hasAnswer && <CompanyAnswer item={item} />}
      {open && (
        <div className="mt-4 flex flex-wrap gap-2 border-t border-line pt-4">
          {item.direction === "invitation" ? (
            <>
              <Button size="sm" onClick={onAccept}>
                <Check className="size-3.5" aria-hidden />
                {t("Принять")}
              </Button>
              <Button variant="ghost" size="sm" onClick={onDecline}>
                <X className="size-3.5" aria-hidden />
                {t("Отклонить")}
              </Button>
            </>
          ) : (
            <Button variant="ghost" size="sm" onClick={onWithdraw}>
              <Undo2 className="size-3.5" aria-hidden />
              {t("Отозвать отклик")}
            </Button>
          )}
        </div>
      )}
    </article>
  );
}

function CompanyAnswer({ item }: { item: Application }) {
  const { labels, formatDate } = useFormats();
  const t = useScreenCopy();
  const summary = useRef<HTMLElement>(null);
  const confirmation = useOnboardingAction("candidate", "application_answer_opened");

  return (
    <details className="mt-3" onToggle={(event) => {
      if (event.currentTarget.open && item.responded_at) confirmation.report(item.id);
    }}>
      <summary ref={summary} className="w-fit cursor-pointer rounded-lg px-2 py-2 text-sm font-medium text-accent">
        {t("Ответ компании")}
      </summary>
      <div className="mt-2 space-y-2 rounded-xl border border-line bg-surface-2 px-4 py-3 text-sm">
        <p>
          <Badge tone={applicationTone[item.status]}>{labels.applicationStatus[item.status]}</Badge>
          {item.responded_at && <span className="ml-2 text-muted">{formatDate(item.responded_at)}</span>}
        </p>
        {item.status === "accepted" && item.contact_method && (
          <p className="break-words">{t("Как связаться:") + " "}{item.contact_method}</p>
        )}
        {item.status === "declined" && item.decline_reason && (
          <p className="whitespace-pre-line break-words">{t("Причина отказа:") + " "}{item.decline_reason}</p>
        )}
        {confirmation.failed && <OnboardingActionError onRetry={() => {
          summary.current?.focus();
          confirmation.retry();
        }} />}
      </div>
    </details>
  );
}
