import { useScreenCopy } from "../../i18n/useScreenCopy";
import { Briefcase, Plus } from "lucide-react";
import { useState } from "react";
import { errorMessage } from "../../api/errors";
import { useSkills } from "../../api/queries";
import type { Vacancy, VacancyStatus } from "../../api/types";
import { Alert } from "../../ui/Alert";
import { PageHeader } from "../../ui/AppShell";
import { Button } from "../../ui/Button";
import { CursorListView } from "../../ui/CursorListView";
import { Dialog } from "../../ui/Dialog";
import { Segmented } from "../../ui/Segmented";
import { useAction } from "../../ui/useAction";
import { useCompany, useDeleteVacancy, useVacancies } from "./hooks";
import { TestPreviewDialog } from "./TestPreviewDialog";
import { VacancyCard, vacancyRank } from "./VacancyCard";
import { VacancyForm } from "./VacancyForm";

type Filter = VacancyStatus | "all";

const FILTERS = [
  { value: "all", label: "Все" },
  { value: "draft", label: "Черновики" },
  { value: "active", label: "Опубликованы" },
  { value: "closed", label: "Закрыты" },
  { value: "blocked", label: "Заблокированы" },
] as const satisfies readonly { value: Filter; label: string }[];

type Editing = { vacancy: Vacancy | null } | null;

export function VacanciesPage() {
  const t = useScreenCopy();
  const company = useCompany();
  const skills = useSkills();
  const [filter, setFilter] = useState<Filter>("all");
  const [editing, setEditing] = useState<Editing>(null);
  const [deleting, setDeleting] = useState<Vacancy | null>(null);
  const [previewing, setPreviewing] = useState<Vacancy | null>(null);
  const blocked = company.data?.status === "blocked";
  const loadError = company.error ?? skills.error;

  return (
    <>
      {loadError && (
        <div className="mb-6">
          <Alert>{t("Не удалось загрузить данные компании:") + " "}{errorMessage(loadError)}</Alert>
        </div>
      )}
      <PageHeader title={t("Вакансии")} text={t("Вакансия живёт 14 дней после публикации — затем продлите её или закройте.")}>
        <Button onClick={() => setEditing({ vacancy: null })} disabled={blocked || !skills.data || !company.data}>
          <Plus className="size-4" aria-hidden />
          {t("Новая вакансия")}
        </Button>
      </PageHeader>
      <div className="mb-6">
        <Segmented label={t("Статус вакансий")} value={filter} options={FILTERS.map(({ value, label }) => ({ value, label: t(label) }))} onChange={setFilter} />
      </div>
      <VacancyList
        status={filter === "all" ? undefined : filter}
        canPublish={company.data?.status === "approved"}
        onCreate={blocked ? undefined : () => setEditing({ vacancy: null })}
        onEdit={(vacancy) => setEditing({ vacancy })}
        onDelete={setDeleting}
        onPreview={setPreviewing}
      />

      <Dialog
        open={editing !== null}
        title={editing?.vacancy ? t("Редактирование вакансии") : t("Новая вакансия")}
        onClose={() => setEditing(null)}
        wide
      >
        {editing && skills.data && (
          <VacancyForm vacancy={editing.vacancy} skills={skills.data} onDone={() => setEditing(null)} />
        )}
      </Dialog>
      <DeleteDialog key={deleting?.id ?? "none"} vacancy={deleting} onClose={() => setDeleting(null)} />
      <TestPreviewDialog key={previewing?.id ?? "none"} vacancy={previewing} onClose={() => setPreviewing(null)} />
    </>
  );
}

type ListProps = {
  status: VacancyStatus | undefined;
  canPublish: boolean;
  onCreate?: () => void;
  onEdit: (v: Vacancy) => void;
  onDelete: (v: Vacancy) => void;
  onPreview: (v: Vacancy) => void;
};

function VacancyList({ status, canPublish, onCreate, ...actions }: ListProps) {
  const t = useScreenCopy();
  const query = useVacancies(status);
  // ponytail: порядок — среди загруженных страниц; при сотнях вакансий сортировать на сервере
  const items = [...query.items].sort((a, b) => vacancyRank(a) - vacancyRank(b));
  return (
    <CursorListView
      query={{ ...query, items }}
      empty={{
        icon: <Briefcase className="size-5" />,
        title: status ? t("Здесь пока пусто") : t("Вакансий пока нет"),
        text: t("Создайте черновик: название, грейд, стек и обязательная зарплатная вилка."),
        action: onCreate && <Button onClick={onCreate}>{t("Создать вакансию")}</Button>,
      }}
    >
      {(v) => <VacancyCard key={v.id} vacancy={v} canPublish={canPublish} {...actions} />}
    </CursorListView>
  );
}

function DeleteDialog({ vacancy, onClose }: { vacancy: Vacancy | null; onClose: () => void }) {
  const t = useScreenCopy();
  const run = useAction();
  const remove = useDeleteVacancy();
  return (
    <Dialog open={vacancy !== null} title={t("Удалить вакансию?")} onClose={onClose} busy={remove.isPending}>
      <p className="text-sm text-muted">
        {t("«{title}» будет удалена без возможности восстановления. Если вакансия просто неактуальна — лучше закройте её.", { title: vacancy?.title ?? "" })}
      </p>
      <div className="mt-6 flex justify-end gap-3">
        <Button variant="ghost" onClick={onClose} disabled={remove.isPending}>
          {t("Отмена")}
        </Button>
        <Button
          variant="danger"
          onClick={() => vacancy && run(remove, vacancy.id, t("Вакансия удалена"), onClose)}
          loading={remove.isPending}
        >
          {t("Удалить")}
        </Button>
      </div>
    </Dialog>
  );
}
