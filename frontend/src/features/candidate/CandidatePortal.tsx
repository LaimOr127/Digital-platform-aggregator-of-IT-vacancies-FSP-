import { Route, Routes } from "react-router";
import { useLocale } from "../../i18n/LocaleProvider";
import { SettingsPage } from "../settings/SettingsPage";
import { candidateApi } from "../../api/endpoints";
import { useNews } from "../../lib/news";
import { fspEnabled } from "../../lib/deployment";
import { AppShell, type NavItem } from "../../ui/AppShell";
import { ApplicationsInbox } from "./applications/ApplicationsInbox";
import { VacancyBoard } from "./applications/VacancyBoard";
import { AssessmentPage } from "./assessment/AssessmentPage";
import { FspPage } from "./fsp/FspPage";
import { InsightsPage } from "./insights/InsightsPage";
import { InterviewsInbox } from "./interviews/InterviewsInbox";
import { OffersInbox } from "./offers/OffersInbox";
import { ProfilePage } from "./ProfilePage";
import { CommercialPage } from "../commercial/CommercialPage";
import { commercialCopy } from "../commercial/copy";

/** Разделы с индикатором нового: где видны их события. */
const NEWS_PATHS = {
  vacancies: "/app/vacancies",
  invitations: "/app/applications",
  responses: "/app/responses",
  interviews: "/app/interviews",
  offers: "/app/offers",
};

function nav(news: Record<string, boolean>, copy: ReturnType<typeof useLocale>["messages"]["nav"]): NavItem[] {
  const item = (to: string, label: string, end?: boolean): NavItem => ({ to, label, end, dot: news[to] });
  return [
    {
      to: "/app",
      label: copy.profile,
      children: [
        item("/app", copy.profileMain, true),
        item("/app/assessment", copy.grade),
        ...(fspEnabled ? [item("/app/fsp", copy.fsp)] : []),
      ],
    },
    {
      to: "/app/vacancies",
      label: copy.search,
      children: [
        item("/app/vacancies", copy.vacancies),
        item("/app/applications", copy.invitations),
        item("/app/responses", copy.responses),
        item("/app/interviews", copy.interviews),
        item("/app/offers", copy.offers),
        item("/app/insights", copy.insights),
      ],
    },
  ];
}

export default function CandidatePortal() {
  const { messages, locale } = useLocale();
  const news = useNews("candidate", candidateApi.updates, candidateApi.markSeen, NEWS_PATHS);
  return (
    <AppShell nav={[...nav(news, messages.nav), { to: "/app/plans", label: commercialCopy[locale].plans }]}>
      <Routes>
        <Route index element={<ProfilePage />} />
        <Route path="settings" element={<SettingsPage />} />
        <Route path="plans" element={<CommercialPage locale={locale} />} />
        <Route path="assessment" element={<AssessmentPage />} />
        <Route path="applications" element={<ApplicationsInbox direction="invitation" />} />
        <Route path="responses" element={<ApplicationsInbox direction="response" />} />
        <Route path="vacancies/:vacancyId?" element={<VacancyBoard />} />
        {fspEnabled && <Route path="fsp" element={<FspPage />} />}
        <Route path="insights" element={<InsightsPage />} />
        <Route path="interviews" element={<InterviewsInbox />} />
        <Route path="offers" element={<OffersInbox />} />
        <Route path="*" element={<ProfilePage />} />
      </Routes>
    </AppShell>
  );
}
