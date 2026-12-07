// Уточнение выдачи: фильтры сужают её, не меняя порядка кандидатов внутри.
import { useScreenCopy } from "../../../i18n/useScreenCopy";
import { useSkills } from "../../../api/queries";
import type { CatalogFilters, FspCategory, Grade, SearchStatus, Specialization, WorkFormat } from "../../../api/types";
import { fspEnabled } from "../../../lib/deployment";
import { useFormats } from "../../../i18n/useFormats";
import { options } from "../../../lib/format";
import { Button } from "../../../ui/Button";
import { CitySelect } from "../../../ui/CitySelect";
import { Field, FieldGroup, Select, Switch } from "../../../ui/form";
import { SkillPicker } from "../../../ui/SkillPicker";

type Props = {
  filters: CatalogFilters;
  fspCategories: FspCategory[];
  onChange: (patch: Partial<CatalogFilters>) => void;
  onReset: () => void;
};

export function FiltersPanel({ filters, fspCategories, onChange, onReset }: Props) {
  const t = useScreenCopy();
  const { labels } = useFormats();
  const skills = useSkills();
  const pick = <T extends string>(value: string) => (value || undefined) as T | undefined;
  return (
    <section aria-label={t("Фильтры")} className="mb-6 flex flex-col gap-4 rounded-2xl border border-line bg-surface p-4">
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-5">
        <Field label={t("Специализация")}>
          <Select
            placeholder={t("Любая")}
            options={options(labels.specialization)}
            value={filters.specialization ?? ""}
            onChange={(e) => onChange({ specialization: pick<Specialization>(e.target.value) })}
          />
        </Field>
        <Field label={t("Грейд")} hint={t("Подтверждённый тестом")}>
          <Select
            placeholder={t("Любой")}
            options={options(labels.grade)}
            value={filters.grade ?? ""}
            onChange={(e) => onChange({ grade: pick<Grade>(e.target.value) })}
          />
        </Field>
        <Field label={t("Формат работы")}>
          <Select
            placeholder={t("Любой")}
            options={options(labels.workFormat)}
            value={filters.work_format ?? ""}
            onChange={(e) => onChange({ work_format: pick<WorkFormat>(e.target.value) })}
          />
        </Field>
        <Field label={t("Город")} hint={t("Живёт в нём или готов к переезду")}>
          <CitySelect
            placeholder={t("Любой")}
            value={filters.city}
            onChange={(e) => onChange({ city: e.target.value || undefined })}
          />
        </Field>
        <Field label={t("Статус поиска")}>
          <Select
            placeholder={t("Любой")}
            options={options({ active: labels.searchStatus.active, open: labels.searchStatus.open })}
            value={filters.search_status ?? ""}
            onChange={(e) => onChange({ search_status: pick<SearchStatus>(e.target.value) })}
          />
        </Field>
        <Field label={t("Сортировка")}>
          <Select
            options={[{ value: "experience_desc", label: t("Сначала с большим стажем (подтверждённые тестом — выше)") }]}
            placeholder={t("По релевантности")}
            value={filters.sort ?? ""}
            onChange={(e) => onChange({ sort: (e.target.value || undefined) as CatalogFilters["sort"] })}
          />
        </Field>
      </div>
      <FieldGroup label={t("Стек")} hint={t("Оставляет кандидатов со всеми выбранными навыками; на порядок выдачи не влияет")}>
        <SkillPicker
          skills={skills.data ?? []}
          value={filters.skill ?? []}
          onChange={(skill) => onChange({ skill })}
          max={10}
        />
      </FieldGroup>
      <div className={fspEnabled ? "grid items-end gap-4 lg:grid-cols-[1fr_1fr_minmax(0,1.2fr)_auto]" : "flex flex-wrap items-end justify-between gap-4"}>
        <Switch
          label={t("Только с категорией")}
          description={t("Грейд подтверждён тестом")}
          checked={filters.confirmed_only ?? false}
          onChange={(e) => onChange({ confirmed_only: e.target.checked })}
        />
        {fspEnabled && <><Switch
          label={t("С достижениями ФСП")}
          description={t("Аккаунт ФСП подтверждён")}
          checked={filters.fsp_only ?? false}
          onChange={(e) => onChange({ fsp_only: e.target.checked })}
        />
        <Field label={t("Достижения ФСП")}>
          <Select
            placeholder={t("Любые")}
            options={fspCategories.map((c) => ({ value: c.slug, label: `${c.title} (${c.candidates})` }))}
            value={filters.fsp_category ?? ""}
            onChange={(e) => onChange({ fsp_category: e.target.value || undefined })}
          />
        </Field></>}
        <Button variant="ghost" onClick={onReset}>
          {t("Сбросить")}
        </Button>
      </div>
    </section>
  );
}
