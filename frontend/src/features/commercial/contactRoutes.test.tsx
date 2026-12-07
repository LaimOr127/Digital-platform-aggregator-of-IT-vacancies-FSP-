import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { Route, Routes } from "react-router";
import { LocaleProvider } from "../../i18n/LocaleProvider";
import { LanguageSelect } from "../../i18n/LanguageSelect";
import { renderWithApp, serveRoutes, json } from "../../test/render";
import EmployerPortal from "../employer/EmployerPortal";
import { VacancyBoard } from "../candidate/applications/VacancyBoard";

vi.mock("../../auth/AuthProvider", () => ({ useAuth: () => ({
  status: "authenticated", user: { id: "user", role: "employer", email: "owner@example.test" }, signOut: vi.fn(),
}) }));
const vacancyId = "c6d84952-4025-4829-bb4c-b1a390aab23d";
const vacancy = { id: vacancyId, title: "QA Engineer", description: "Test role", specialization: "qa", grade: "junior", work_formats: ["remote"],
  city: null, salary_min: 100000, salary_max: 150000, skills: [], expires_at: null, company: { name: "Example employer" },
  match: { score: 64, summary: "", factors: [] }, application_status: null };

afterEach(() => { vi.unstubAllGlobals(); localStorage.clear(); });

describe("B contact entry points with the A locale provider", () => {
  it("opens contact management from employer navigation and keeps the shared language", async () => {
    localStorage.setItem("itmatch.locale", "en");
    serveRoutes({
      "/employer/company": () => json({ id: "company", name: "Example employer", status: "approved" }),
      "/employer/updates": () => json({ renew_due: 0 }),
      "/employer/recruiter-contacts/recruiter": () => json({ error: { code: "not_found", message: "unconfigured" } }, 404),
      "/employer/recruiter-contacts/company_inbox": () => json({ error: { code: "forbidden", message: "owner required" } }, 403),
    });
    renderWithApp(<LocaleProvider><Routes><Route path="/company/*" element={<EmployerPortal />} /></Routes></LocaleProvider>, "/company/settings");
    await userEvent.click(screen.getByRole("link", { name: "Contacts" }));
    expect(await screen.findByRole("heading", { name: "Contact settings for candidates" })).toBeInTheDocument();
    expect(await screen.findByText("This contact has not been configured yet.")).toBeInTheDocument();
    expect(await screen.findByText("Only the organization owner can change its shared contact.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("link", { name: "Settings" }));
    await userEvent.selectOptions(screen.getByRole("combobox", { name: "Interface language" }), "ru");
    await userEvent.click(screen.getByRole("link", { name: "Контакты" }));
    expect(await screen.findByRole("heading", { name: "Контакты для кандидатов" })).toBeInTheDocument();
  });

  it("navigates from a vacancy card to contacts, without revealing or spending on navigation", async () => {
    localStorage.setItem("itmatch.locale", "en");
    const fetch = serveRoutes({
      "/candidate/vacancies": () => json({ items: [vacancy], next_cursor: null }),
      [`/candidate/vacancies/${vacancyId}`]: () => json(vacancy),
      [`/candidate/vacancies/${vacancyId}/recruiter-contacts`]: () => json({ recipients: [], quota: {
        limit: 3, remaining: 2, reset_at: "2099-12-08T00:00:00Z", window_timezone: "Europe/Moscow", unlimited: false,
      } }),
    });
    renderWithApp(<LocaleProvider><LanguageSelect /><Routes><Route path="/app/vacancies/:vacancyId?" element={<VacancyBoard />} /></Routes></LocaleProvider>, "/app/vacancies");
    await userEvent.click(await screen.findByRole("link", { name: "Details and contacts" }));
    await userEvent.click(await screen.findByRole("button", { name: "Employer contacts" }));
    expect(await screen.findByText("Remaining: 2 of 3")).toBeInTheDocument();
    expect(screen.getByText("No contacts are available yet.")).toBeInTheDocument();
    expect(fetch.mock.calls.some(([, init]) => init?.method === "POST")).toBe(false);
    await userEvent.selectOptions(screen.getByRole("combobox", { name: "Interface language" }), "ru");
    expect(screen.getByText("Осталось: 2 из 3")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Закрыть контакты" })).toBeInTheDocument();
  });
});
