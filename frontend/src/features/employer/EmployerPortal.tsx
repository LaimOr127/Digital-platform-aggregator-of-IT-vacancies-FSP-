import { useScreenCopy } from "../../i18n/useScreenCopy";
import { Route, Routes } from "react-router";
import { useLocale } from "../../i18n/LocaleProvider";
import { SettingsPage } from "../settings/SettingsPage";
import { employerApi } from "../../api/endpoints";
import type { Company } from "../../api/types";
import { useFormats } from "../../i18n/useFormats";
import { companyTone } from "../../lib/tones";
import { Alert } from "../../ui/Alert";
import { useNews } from "../../lib/news";
import { AppShell, type NavItem } from "../../ui/AppShell";
import { Badge } from "../../ui/Badge";
import { ApplicationsPage } from "./applications/ApplicationsPage";
import { CatalogPage } from "./catalog/CatalogPage";
import { CompanyPage } from "./CompanyPage";
import { useCompany, useRenewDue } from "./hooks";
import { InterviewsPage } from "./interviews/InterviewsPage";
import { EmployerOffersPage } from "./offers/EmployerOffersPage";
import { TasksPage } from "./tasks/TasksPage";
import { VacanciesPage } from "./VacanciesPage";
import { RecruiterContactSettingsPage } from "../commercial/RecruiterContactSettingsPage";
import { commercialCopy } from "../commercial/copy";
import { CommercialPage } from "../commercial/CommercialPage";

const navItems = (copy: ReturnType<typeof useLocale>["messages"]["nav"]): NavItem[] => [
  { to: "/company", label: copy.employerVacancies, end: true },
  { to: "/company/catalog", label: copy.catalog },
  { to: "/company/applications", label: copy.applications },
  { to: "/company/tasks", label: copy.tasks },
  { to: "/company/interviews", label: copy.interviews },
  { to: "/company/offers", label: copy.offers },
  { to: "/company/profile", label: copy.company },
];

/** Разделы с индикатором нового: где видны их события. */
const NEWS_PATHS = {
  applications: "/company/applications",
  tasks: "/company/tasks",
  interviews: "/company/interviews",
  offers: "/company/offers",
};

export default function EmployerPortal() {
  const { messages, locale } = useLocale();
  const company = useCompany();
  const news = useNews("employer", employerApi.updates, employerApi.markSeen, NEWS_PATHS);
  const renewDue = useRenewDue();
  // вакансии к продлению держат точку, пока их не продлят
  const nav = [...navItems(messages.nav), { to: "/company/contacts", label: commercialCopy[locale].contactsNav }, { to: "/company/plans", label: commercialCopy[locale].plans }]
    .map((item) => ({ ...item, dot: item.to === "/company" ? renewDue > 0 : news[item.to] }));
  return (
    <AppShell nav={nav}>
      {company.data && <CompanyBanner company={company.data} />}
      <Routes>
        <Route index element={<VacanciesPage />} />
        <Route path="settings" element={<SettingsPage />} />
        <Route path="contacts" element={<RecruiterContactSettingsPage locale={locale} />} />
        <Route path="plans" element={<CommercialPage locale={locale} />} />
        <Route path="catalog" element={<CatalogPage company={company.data} />} />
        <Route path="applications" element={<ApplicationsPage />} />
        <Route path="tasks" element={<TasksPage company={company.data} />} />
        <Route path="interviews" element={<InterviewsPage />} />
        <Route path="profile" element={<CompanyPage />} />
        <Route path="offers" element={<EmployerOffersPage />} />
        <Route path="*" element={<VacanciesPage />} />
      </Routes>
    </AppShell>
  );
}

function CompanyBanner({ company }: { company: Company }) {
  const { labels } = useFormats();
  const t = useScreenCopy();
  return (
    <div className="mb-8 flex flex-col gap-4">
      <div className="flex flex-wrap items-center gap-3">
        <span className="text-lg font-semibold">{company.name}</span>
        <Badge tone={companyTone[company.status]}>{labels.companyStatus[company.status]}</Badge>
      </div>
      {company.status === "pending" && (
        <Alert tone="warn">
          {t("Компания на проверке у модератора. Готовьте черновики вакансий — публикация, каталог и приглашения откроются сразу после проверки.")}
        </Alert>
      )}
      {company.status === "blocked" && (
        <Alert>{t("Компания заблокирована модератором: вакансии скрыты, каталог и офферы недоступны.")}</Alert>
      )}
    </div>
  );
}
