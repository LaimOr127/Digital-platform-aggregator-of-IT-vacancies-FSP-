import { useScreenCopy } from "../../i18n/useScreenCopy";
import { zodResolver } from "@hookform/resolvers/zod";
import { Controller, useForm } from "react-hook-form";
import type { Skill, Vacancy } from "../../api/types";
import { useFormats } from "../../i18n/useFormats";
import { options } from "../../lib/format";
import { applyServerErrors } from "../../lib/forms";
import { Button } from "../../ui/Button";
import { Field, FieldGroup, Input, MoneyInput, Select, Textarea } from "../../ui/form";
import { CitySelect } from "../../ui/CitySelect";
import { ChipGroup } from "../../ui/ChipGroup";
import { SkillPicker } from "../../ui/SkillPicker";
import { useToast } from "../../ui/Toast";
import { useCreateVacancy, useUpdateVacancy } from "./hooks";
import { MarketHint } from "./MarketHint";
import { emptyVacancy, vacancySchema, vacancyToForm, type VacancyFormInput, type VacancyFormOutput } from "./schemas";

const FIELDS = ["title", "description", "specialization", "grade", "work_formats", "city", "salary_min", "salary_max", "skills"];

type Props = { vacancy: Vacancy | null; skills: Skill[]; onDone: () => void };

export function VacancyForm({ vacancy, skills, onDone }: Props) {
  const { labels } = useFormats();
  const t = useScreenCopy();
  const notify = useToast();
  const create = useCreateVacancy();
  const update = useUpdateVacancy();
  const form = useForm<VacancyFormInput, unknown, VacancyFormOutput>({
    resolver: zodResolver(vacancySchema),
    defaultValues: vacancy ? vacancyToForm(vacancy) : emptyVacancy,
  });
  const { register, control, formState } = form;
  const { errors, isSubmitting } = formState;

  const onSubmit = form.handleSubmit(async (values) => {
    try {
      if (vacancy) await update.mutateAsync({ id: vacancy.id, body: values });
      else await create.mutateAsync(values);
      notify(vacancy ? t("Вакансия сохранена") : t("Черновик вакансии создан"));
      onDone();
    } catch (err) {
      const message = applyServerErrors(err, form.setError, FIELDS);
      if (message) notify(message, "error");
    }
  });

  return (
    <form onSubmit={onSubmit} noValidate className="grid gap-5 sm:grid-cols-2">
      <Field label={t("Название")} error={errors.title?.message} className="sm:col-span-2">
        <Input placeholder={t("Backend-разработчик (Python)")} {...register("title")} />
      </Field>
      <Field label={t("Специализация")} error={errors.specialization?.message} hint={t("По ней и грейду строится подборка кандидатов")}>
        <Select options={options(labels.specialization)} {...register("specialization")} />
      </Field>
      <Field label={t("Грейд")} error={errors.grade?.message}>
        <Select options={options(labels.grade)} {...register("grade")} />
      </Field>
      <FieldGroup label={t("Формат работы")} error={errors.work_formats?.message} hint={t("Можно выбрать несколько вариантов")} className="sm:col-span-2">
        <Controller
          control={control}
          name="work_formats"
          render={({ field }) => <ChipGroup options={options(labels.workFormat)} value={field.value} onChange={field.onChange} />}
        />
      </FieldGroup>
      <Field label={t("Зарплата от, ₽")} error={errors.salary_min?.message} hint={t("Вилка обязательна, до вычета налогов")}>
        <MoneyInput {...register("salary_min")} />
      </Field>
      <Field label={t("Зарплата до, ₽")} error={errors.salary_max?.message}>
        <MoneyInput {...register("salary_max")} />
      </Field>
      <MarketHint control={control} />
      <Controller
        control={control}
        name="city"
        render={({ field }) => (
          <Field label={t("Город")} error={errors.city?.message} hint={t("Для удалёнки можно не указывать")} className="sm:col-span-2">
            <CitySelect value={field.value} onChange={field.onChange} onBlur={field.onBlur} name={field.name} placeholder={t("Не указан")} />
          </Field>
        )}
      />
      <FieldGroup label={t("Навыки")} error={errors.skills?.message} className="sm:col-span-2">
        <Controller
          control={control}
          name="skills"
          render={({ field }) => <SkillPicker skills={skills} value={field.value} onChange={field.onChange} max={30} />}
        />
      </FieldGroup>
      <Field label={t("Описание")} error={errors.description?.message} className="sm:col-span-2">
        <Textarea rows={6} placeholder={t("Задачи, команда, условия")} {...register("description")} />
      </Field>
      <div className="flex justify-end gap-3 sm:col-span-2">
        <Button variant="ghost" onClick={onDone}>
          {t("Отмена")}
        </Button>
        <Button type="submit" loading={isSubmitting}>
          {vacancy ? t("Сохранить") : t("Создать черновик")}
        </Button>
      </div>
    </form>
  );
}
