import { useMutation, useQuery } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { Link } from "react-router";
import { api } from "../../../api/client";
import { errorMessage } from "../../../api/errors";
import type { components } from "../../../api/schema";
import { useLocale } from "../../../i18n/LocaleProvider";
import { Button } from "../../../ui/Button";
import { Card, CardTitle } from "../../../ui/Card";

type Schema = components["schemas"];
const path = "/candidate/auto-responses";
const control = "w-full min-h-11 rounded-xl border border-line bg-surface-2 px-3";
const reasons: Record<Schema["AutoResponseReason"], [string, string]> = {
  sent: ["Отклик отправлен", "Application sent"],
  queued: ["Ожидает отправки", "Queued"],
  enabled: ["Подборка подтверждена", "Selection confirmed"],
  paused: ["Отправка приостановлена", "Sending paused"],
  superseded: ["Заменено новой подборкой", "Replaced by a new selection"],
  plan_inactive: ["Подписка неактивна", "Subscription inactive"],
  consent_revoked: ["Согласие отозвано", "Consent withdrawn"],
  stale_profile: ["Профиль изменился", "Profile changed"],
  open_company_pair: ["Уже есть открытый диалог с компанией", "A conversation already exists"],
  contacts_required: ["Добавьте контакты в профиле", "Add contact details to your profile"],
  budget_exhausted: ["Лимит исчерпан", "Limit reached"],
  excluded: ["Исключено правилами", "Excluded by your rules"],
  filter_mismatch: ["Вакансия не подходит по правилам", "Does not match your rules"],
  vacancy_unavailable: ["Вакансия больше недоступна", "Vacancy unavailable"],
  unsupported_origin: ["Вакансия на внешней площадке", "External vacancy"],
  manual_language_unknown: ["Язык вакансии не указан", "Vacancy language is unknown"],
  manual_required_questions: ["Нужен ответ на вопросы компании", "Employer questions need a reply"],
};

export function AutoResponsesPage({ actorId }: { actorId: string }) {
  const { locale } = useLocale();
  const en = locale === "en";
  const t = (ru: string, english: string) => en ? english : ru;
  const [preview, setPreview] = useState<Schema["PreviewResult"]>();
  const [notice, setNotice] = useState("");
  const auth = { expectedSubject: actorId };
  const status = useQuery({
    queryKey: ["auto-responses", actorId, "status"],
    queryFn: () => api<Schema["AutoResponseStatus"]>("GET", path + "/status", auth),
  });
  const journal = useQuery({
    queryKey: ["auto-responses", actorId, "journal"],
    queryFn: () => api<Schema["Page_JournalItem_"]>("GET", path + "/journal", auth),
    refetchInterval: 5000,
  });
  const check = useMutation({
    mutationFn: (body: Schema["PreviewIn"]) => api<Schema["PreviewResult"]>("POST", path + "/preview", { ...auth, body }),
    onSuccess: setPreview,
    onError: () => { void status.refetch(); },
  });
  const enable = useMutation({
    mutationFn: (preview_id: string) => api<Schema["EnableResult"]>("POST", path + "/enable", { ...auth, body: { preview_id } }),
    onSuccess: ({ enqueued }) => {
      setNotice(t(`Добавлено в очередь: ${enqueued}`, `Queued: ${enqueued}`));
      setPreview(undefined);
      void journal.refetch();
    },
  });
  const pause = useMutation({
    mutationFn: () => api("POST", path + "/pause", auth),
    onSuccess: () => {
      setPreview(undefined);
      setNotice(t("Неотправленные отклики остановлены", "Unsent applications paused"));
      void journal.refetch();
    },
  });
  const busy = check.isPending || enable.isPending || pause.isPending;
  const limit = status.data?.daily_limit ?? 0;
  const matches = preview?.items.filter(item => item.reason === null) ?? [];
  const slots = preview ? Math.max(0, preview.budget_limit - preview.spent - preview.reserved) : 0;
  const error = check.error || enable.error || pause.error || status.error || journal.error;
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!status.data?.plus_active || busy) return;
    const fields = new FormData(event.currentTarget);
    const grade = fields.get("grade") as Schema["Grade"] | "";
    const specialization = fields.get("specialization") as Schema["Specialization"] | "";
    const city = String(fields.get("city") ?? "").trim();
    enable.reset();
    pause.reset();
    setPreview(undefined);
    setNotice("");
    check.mutate({
      profile_version: status.data.profile_version,
      rules: {
        grades: grade ? [grade] : [], specializations: specialization ? [specialization] : [],
        cities: city ? [city] : [], languages: [], excluded_company_ids: [], excluded_vacancy_ids: [],
        budget_limit: Number(fields.get("budget")), budget_window_seconds: 86400,
      },
    });
  }

  return (
    <main className="mx-auto max-w-3xl space-y-4">
      <h1 className="text-3xl font-semibold">{t("Автоотклики", "Auto-apply")}</h1>
      {status.isPending && <p role="status">{t("Загрузка…", "Loading…")}</p>}
      {status.data && !limit && <Card>{t("Автоотклики пока недоступны на этом стенде.", "Auto-apply is unavailable on this server.")}</Card>}
      {limit > 0 && !status.data?.plus_active && (
        <Card>{t("Автоотклики доступны с Plus.", "Auto-apply requires Plus.")}{" "}
          <Link className="text-accent underline" to="/app/plans">{t("Тарифы", "Plans")}</Link>
        </Card>
      )}
      {status.data?.plus_active && (
        <Card>
          <CardTitle>{t("Правила подборки", "Selection rules")}</CardTitle>
          <p className="mt-2 text-sm text-muted">{t("Отправим отклики на вакансии из подтверждённой подборки.", "Applications are sent to jobs in the selection you confirm.")}</p>
          <form onSubmit={submit} onChange={() => setPreview(undefined)} className="mt-4 space-y-4">
            <fieldset disabled={busy} className="grid gap-4 sm:grid-cols-2">
              <label>{t("Специализация", "Specialization")}
                <select name="specialization" className={control}>
                  <option value="">{t("Любая", "Any")}</option>
                  {["backend", "frontend", "mobile", "data", "devops", "qa", "security"].map(value => <option key={value}>{value}</option>)}
                </select>
              </label>
              <label>{t("Уровень", "Level")}
                <select name="grade" className={control}>
                  <option value="">{t("Любой", "Any")}</option>
                  {["intern", "junior", "middle", "senior", "lead"].map(value => <option key={value}>{value}</option>)}
                </select>
              </label>
              <label>{t("Город", "City")}
                <input name="city" className={control} maxLength={100} />
              </label>
              <label>{t("Лимит на 24 часа", "Limit per 24 hours")}
                <input name="budget" type="number" min={1} max={limit} defaultValue={1} required className={control} />
              </label>
            </fieldset>
            <Button type="submit" disabled={busy} loading={check.isPending}>{t("Посмотреть подборку", "Preview selection")}</Button>
          </form>
        </Card>
      )}
      {preview && (
        <Card className="space-y-3">
          <CardTitle>{t("Перед отправкой", "Before sending")}</CardTitle>
          <p>{t("Из этой подборки работодателям будут отправлены ваши имя и контакты из профиля.", "Employers in this selection will receive your name and contact details from your profile.")}</p>
          <p>{t(`Можно отправить откликов: ${Math.min(matches.length, slots)}`, `Applications that can be sent: ${Math.min(matches.length, slots)}`)}</p>
          {!matches.length && <p>{t("Подходящих вакансий нет. Измените правила и попробуйте снова.", "No matches. Adjust your rules and try again.")}</p>}
          <ul className="space-y-2">
            {preview.items.map(item => <li key={item.vacancy_id}>
              <Link className="text-accent underline" to={`/app/vacancies/${item.vacancy_id}`}>{item.title}</Link>
              {item.reason && <p className="text-sm text-muted">{reasons[item.reason][en ? 1 : 0]}</p>}
            </li>)}
          </ul>
          {preview.truncated && <p className="text-muted">{t("Показаны первые 50 вакансий.", "Showing the first 50 vacancies.")}</p>}
          <Button disabled={busy || !matches.length || !slots} onClick={() => enable.mutate(preview.preview_id)}>
            {t("Подтвердить отправку", "Confirm sending")}
          </Button>
        </Card>
      )}
      {notice && <p role="status">{notice}</p>}
      {error && <p role="alert" className="text-danger">{errorMessage(error)}</p>}
      <Card className="space-y-3">
        <CardTitle>{t("Последние действия", "Recent activity")}</CardTitle>
        {journal.data?.items.length === 0 && <p className="text-muted">{t("Откликов пока нет.", "No activity yet.")}</p>}
        <ul className="space-y-2">
          {journal.data?.items.map(item => <li key={item.id}>
            {reasons[item.reason][en ? 1 : 0]}{" "}
            <time className="text-muted" dateTime={item.created_at}>{new Date(item.created_at).toLocaleString(en ? "en-GB" : "ru-RU")}</time>
          </li>)}
        </ul>
        <Button variant="secondary" disabled={busy} onClick={() => pause.mutate()}>{t("Остановить неотправленные", "Pause unsent applications")}</Button>
      </Card>
    </main>
  );
}
