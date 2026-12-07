// Выход на контакт: приглашение конкретному кандидату с описанием, вилкой и способом связи.
import { useScreenCopy } from "../../../i18n/useScreenCopy";
import { zodResolver } from "@hookform/resolvers/zod";
import { Send } from "lucide-react";
import { Controller, useForm } from "react-hook-form";
import type { CandidateCard, Company, Vacancy } from "../../../api/types";
import { useFormats } from "../../../i18n/useFormats";
import { options } from "../../../lib/format";
import { applyServerErrors } from "../../../lib/forms";
import { Button } from "../../../ui/Button";
import { CitySelect } from "../../../ui/CitySelect";
import { Dialog } from "../../../ui/Dialog";
import { Field, Input, MoneyInput, Select, Textarea } from "../../../ui/form";
import { useToast } from "../../../ui/Toast";
import { useSendInvitation } from "./hooks";
import { invitationDefaults, invitationSchema, type InvitationFormInput, type InvitationFormOutput } from "./schemas";

const FIELDS = ["vacancy_id", "title", "description", "grade", "work_format", "city", "salary_min", "salary_max", "contact_method"];

type Props = {
  candidate: CandidateCard | null;
  vacancies: Vacancy[];
  vacancyId?: string;
  company: Company | undefined;
  onClose: () => void;
};

/** Монтируется заново для каждого кандидата (key): форма не переносится между кандидатами. */
export function InvitationDialog({ candidate, onClose, ...rest }: Props) {
  const t = useScreenCopy();
  return (
    <Dialog open={candidate !== null} title={t("Пригласить кандидата")} onClose={onClose} wide>
      {candidate && <InvitationForm candidate={candidate} onDone={onClose} {...rest} />}
    </Dialog>
  );
}

type FormProps = Omit<Props, "candidate" | "onClose"> & { candidate: CandidateCard; onDone: () => void };

function InvitationForm({ candidate, vacancies, vacancyId, company, onDone }: FormProps) {
  const t = useScreenCopy();
  const { labels } = useFormats();
  const notify = useToast();
  const send = useSendInvitation();
  const form = useForm<InvitationFormInput, unknown, InvitationFormOutput>({
    resolver: zodResolver(invitationSchema),
    defaultValues: invitationDefaults(vacancies.find((v) => v.id === vacancyId), company),
  });
  const { errors, isSubmitting } = form.formState;

  // выбор вакансии заполняет предложение её условиями — их можно поправить
  const pickVacancy = (id: string) => form.reset(invitationDefaults(vacancies.find((v) => v.id === id), company));

  const onSubmit = form.handleSubmit(async (values) => {
    try {
      await send.mutateAsync({ ...values, anon_id: candidate.anon_id });
      notify(t("Приглашение отправлено — статус виден в «Приглашениях и откликах»"));
      onDone();
    } catch (err) {
      const message = applyServerErrors(err, form.setError, FIELDS);
      if (message) notify(message, "error");
    }
  });

  return (
    <form onSubmit={onSubmit} noValidate className="grid gap-5 sm:grid-cols-2">
      <p className="text-sm text-muted sm:col-span-2">
        {t("Кандидат #")}{candidate.anon_id.slice(0, 6).toUpperCase()}
        {candidate.category ? ` · ${candidate.category.title}` : ""}{t(". Он увидит предложение, вилку, название компании и способ связи; его имя и контакты откроются, когда он примет приглашение.")}
      </p>
      <Field label={t("Вакансия (необязательно)")} className="sm:col-span-2" hint={t("Заполнит предложение условиями вакансии")}>
        <Select
          placeholder={t("Без вакансии")}
          options={vacancies.map((v) => ({ value: v.id, label: v.title }))}
          {...form.register("vacancy_id", { onChange: (e) => pickVacancy(e.target.value) })}
        />
      </Field>
      <Field label={t("Должность")} error={errors.title?.message} className="sm:col-span-2">
        <Input placeholder={t("Backend-разработчик (Python)")} {...form.register("title")} />
      </Field>
      <Field label={t("Описание предложения")} error={errors.description?.message} className="sm:col-span-2">
        <Textarea rows={4} placeholder={t("Задачи, команда, условия")} {...form.register("description")} />
      </Field>
      <Field label={t("Грейд")} error={errors.grade?.message}>
        <Select options={options(labels.grade)} {...form.register("grade")} />
      </Field>
      <Field label={t("Формат работы")} error={errors.work_format?.message}>
        <Select options={options(labels.workFormat)} {...form.register("work_format")} />
      </Field>
      <Field label={t("Зарплата от, ₽")} error={errors.salary_min?.message} hint={t("Вилка обязательна, до вычета налогов")}>
        <MoneyInput {...form.register("salary_min")} />
      </Field>
      <Field label={t("Зарплата до, ₽")} error={errors.salary_max?.message}>
        <MoneyInput {...form.register("salary_max")} />
      </Field>
      <Controller
        control={form.control}
        name="city"
        render={({ field }) => (
          <Field label={t("Город")} error={errors.city?.message} hint={t("Для удалёнки можно не указывать")}>
            <CitySelect value={field.value} onChange={field.onChange} onBlur={field.onBlur} name={field.name} placeholder={t("Не указан")} />
          </Field>
        )}
      />
      <Field label={t("Как связаться с вами")} error={errors.contact_method?.message}>
        <Input placeholder="Telegram @hr, hr@company.ru" {...form.register("contact_method")} />
      </Field>
      <div className="flex justify-end gap-3 sm:col-span-2">
        <Button variant="ghost" onClick={onDone}>
          {t("Отмена")}
        </Button>
        <Button type="submit" loading={isSubmitting}>
          <Send className="size-4" aria-hidden />
          {t("Отправить приглашение")}
        </Button>
      </div>
    </form>
  );
}
