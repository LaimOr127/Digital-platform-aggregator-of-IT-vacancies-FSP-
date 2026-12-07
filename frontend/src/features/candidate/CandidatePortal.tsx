import { Route, Routes } from "react-router";
import { useState } from "react";
import { useLocale } from "../../i18n/LocaleProvider";
import { useAuth } from "../../auth/AuthProvider";
import { SettingsPage } from "../settings/SettingsPage";
import { candidateApi } from "../../api/endpoints";
import { useNews } from "../../lib/news";
import { fspEnabled } from "../../lib/deployment";
import { AppShell, type NavItem } from "../../ui/AppShell";
import { ApplicationsInbox } from "./applications/ApplicationsInbox";
import { AutoResponsesPage } from "./applications/AutoResponsesPage";
import { VacancyBoard } from "./applications/VacancyBoard";
import { AssessmentPage } from "./assessment/AssessmentPage";
import { FspPage } from "./fsp/FspPage";
import { InsightsPage } from "./insights/InsightsPage";
import { InterviewsInbox } from "./interviews/InterviewsInbox";
import { OffersInbox } from "./offers/OffersInbox";
import { ProfilePage } from "./ProfilePage";
import { CommercialPage } from "../commercial/CommercialPage";
import { commercialCopy } from "../commercial/copy";
import BatchPage from "./import/BatchPage";
import { ImportWorkspace } from "./import/ImportWorkspace";
import NewImportPage from "./import/NewImportPage";
import type { MemoryFiles } from "./import/batch";

/** Разделы с индикатором нового: где видны их события. */
const NEWS_PATHS = {
  vacancies: "/app/vacancies",
  invitations: "/app/applications",
  responses: "/app/responses",
  interviews: "/app/interviews",
  offers: "/app/offers",
};

function nav(news: Record<string, boolean>, copy: ReturnType<typeof useLocale>["messages"]["nav"], auto: string): NavItem[] {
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
        item("/app/auto-responses", auto),
        item("/app/interviews", copy.interviews),
        item("/app/offers", copy.offers),
        item("/app/insights", copy.insights),
      ],
    },
  ];
}

export default function CandidatePortal() {
  const { user } = useAuth();
  return user ? <CandidateRoutes key={user.id} actorId={user.id} /> : null;
}

function CandidateRoutes({ actorId }: { actorId: string }) {
  const { messages, locale } = useLocale();
  const news = useNews("candidate", candidateApi.updates, candidateApi.markSeen, NEWS_PATHS);
  const [files] = useState(() => new Map<string, MemoryFiles>());
  return (
    <AppShell nav={[...nav(news, messages.nav, locale === "en" ? "Auto-apply" : "Автоотклики"), { to: "/app/plans", label: commercialCopy[locale].plans }]}>
      <Routes>
        <Route element={<ImportWorkspace actorId={actorId} files={files} />}>
          <Route index element={<></>} />
          <Route path="imports/new" element={<NewImportPage />} />
          <Route path="imports/:batchId" element={<BatchPage />} />
        </Route>
        <Route path="settings" element={<SettingsPage />} />
        <Route path="plans" element={<CommercialPage locale={locale} />} />
        <Route path="assessment" element={<AssessmentPage />} />
        <Route path="applications" element={<ApplicationsInbox direction="invitation" />} />
        <Route path="responses" element={<ApplicationsInbox direction="response" />} />
        <Route path="auto-responses" element={<AutoResponsesPage actorId={actorId} />} />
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
