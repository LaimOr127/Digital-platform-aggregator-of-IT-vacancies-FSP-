import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { Route, Routes } from "react-router";
import type { ContactDirectory, ContactQuota, RevealedContact } from "../../api/recruiterContacts";
import type { AccountPreferences, PreferencesInitializePatch, PreferencesPatch } from "../../api/types";
import { LocaleProvider } from "../../i18n/LocaleProvider";
import { bodyOf, json, renderWithApp, serveRoutes } from "../../test/render";
import CandidatePortal from "../candidate/CandidatePortal";
import EmployerPortal from "../employer/EmployerPortal";

let role: "candidate" | "employer";
vi.mock("../../auth/AuthProvider", () => ({ useAuth: () => ({
  status: "authenticated", user: { id: `${role}-account`, role, email: `${role}@example.test` }, signOut: vi.fn(),
}) }));
const vacancyId = "c6d84952-4025-4829-bb4c-b1a390aab23d";
const vacancy = { id: vacancyId, title: "QA Engineer", description: "Test role", specialization: "qa", grade: "junior", work_formats: ["remote"],
  city: null, salary_min: 100000, salary_max: 150000, skills: [], expires_at: null, company: { name: "Example employer" },
  match: { score: 64, summary: "", factors: [] }, application_status: null };

const preferencesPath = "/account/preferences";

function preferencesRoute(preferences: AccountPreferences) {
  return (init?: RequestInit) => {
    if (init?.method === "PATCH") {
      const patch = JSON.parse(String(init.body)) as PreferencesPatch | PreferencesInitializePatch;
      // These accounts already have a saved locale and time zone, so initialization is a no-op.
      if (!("initialize" in patch)) Object.assign(preferences, patch);
    } else if (init?.method !== "GET") {
      return json({ error: { code: "method_not_allowed", message: "Use GET or PATCH" } }, 405);
    }
    return json(preferences);
  };
}

async function switchToRussian(user: ReturnType<typeof userEvent.setup>, fetch: ReturnType<typeof serveRoutes>) {
  await user.click(screen.getByRole("link", { name: "Settings" }));
  const picker = await screen.findByRole("combobox", { name: "Interface language" });
  expect(picker).toHaveValue("en");
  await user.selectOptions(picker, "ru");
  expect(await screen.findByText("Настройки сохранены")).toBeInTheDocument();
  expect(bodyOf(fetch, preferencesPath)).toEqual({ locale: "ru" });
}

afterEach(() => {
  vi.unstubAllGlobals();
  document.documentElement.lang = "ru";
});

describe("B contact entry points with the A locale provider", () => {
  it("opens contact management from employer navigation and keeps the shared language", async () => {
    role = "employer";
    const user = userEvent.setup();
    const initialPreferences: AccountPreferences = { locale: "en", country: "GB", currency: "GBP", timezone: "Europe/London" };
    const preferences = { ...initialPreferences };
    const fetch = serveRoutes({
      [preferencesPath]: preferencesRoute(preferences),
      "/account/onboarding": () => json({ role, status: "skipped", steps: [] }),
      "/employer/company": () => json({ id: "company", name: "Example employer", status: "approved" }),
      "/employer/updates": () => json({ renew_due: 0 }),
      "/employer/vacancies": () => json({ items: [], next_cursor: null }),
      "/public/skills": () => json([]),
      "/employer/recruiter-contacts/recruiter": () => json({ error: { code: "not_found", message: "unconfigured" } }, 404),
      "/employer/recruiter-contacts/company_inbox": () => json({ error: { code: "forbidden", message: "owner required" } }, 403),
    });
    renderWithApp(<LocaleProvider><Routes><Route path="/company/*" element={<EmployerPortal />} /></Routes></LocaleProvider>, "/company");
    await user.click(await screen.findByRole("link", { name: "Contacts" }));
    expect(await screen.findByRole("heading", { name: "Contact settings for candidates" })).toBeInTheDocument();
    expect(await screen.findByText("This contact has not been configured yet.")).toBeInTheDocument();
    expect(await screen.findByText("Only the organization owner can change its shared contact.")).toBeInTheDocument();
    await switchToRussian(user, fetch);
    expect(preferences).toEqual({ ...initialPreferences, locale: "ru" });
    await user.click(screen.getByRole("link", { name: "Контакты" }));
    expect(await screen.findByRole("heading", { name: "Контакты для кандидатов" })).toBeInTheDocument();
    expect(await screen.findByText("Контакт ещё не настроен.")).toBeInTheDocument();
  });

  it("navigates from a vacancy card to contacts, without revealing or spending on navigation", async () => {
    role = "candidate";
    const user = userEvent.setup();
    const initialPreferences: AccountPreferences = { locale: "en", country: "KZ", currency: "KZT", timezone: "Asia/Almaty" };
    const preferences = { ...initialPreferences };
    const quota = { limit: 3, remaining: 2, reset_at: "2099-12-08T00:00:00Z", window_timezone: "Europe/Moscow", unlimited: false } satisfies ContactQuota;
    const listPath = `/candidate/vacancies/${vacancyId}/recruiter-contacts`;
    const recipientId = "0aacc9bf-2284-47a6-a79c-f991fbb5bdd0";
    const directory: ContactDirectory = {
      recipients: [{ id: recipientId, kind: "recruiter", display_name: "Example recruiter", previously_opened: false, channels: ["email"] }],
      quota,
    };
    const fetch = serveRoutes({
      [preferencesPath]: preferencesRoute(preferences),
      "/account/onboarding": () => json({ role, status: "skipped", steps: [] }),
      "/candidate/updates": () => json({}),
      "/candidate/updates/seen": () => json(null, 204),
      "/candidate/vacancies": () => json({ items: [vacancy], next_cursor: null }),
      [`/candidate/vacancies/${vacancyId}`]: () => json(vacancy),
      [listPath]: () => json(directory),
      [`${listPath}/${recipientId}/reveal`]: (init) => {
        if (init?.method !== "POST") return json({}, 405);
        quota.remaining -= 1;
        return json({ recipient_id: recipientId, channel: "email", address: "recruiter@example.test", first_opening: true, quota } satisfies RevealedContact);
      },
    });
    function expectNoReveal() {
      expect(fetch).not.toHaveBeenCalledWith(
        expect.stringMatching(/\/recruiter-contacts\/[^/]+\/reveal$/),
        expect.objectContaining({ method: "POST" }),
      );
      expect(quota.remaining).toBe(2);
    }

    renderWithApp(<LocaleProvider><Routes><Route path="/app/*" element={<CandidatePortal />} /></Routes></LocaleProvider>, "/app/vacancies");
    await user.click(await screen.findByRole("link", { name: "Details and contacts" }));
    const openContacts = await screen.findByRole("button", { name: "Employer contacts" });
    expectNoReveal();

    await user.click(openContacts);
    expect(await screen.findByRole("button", { name: "Show: Email" })).toBeEnabled();
    expect(await screen.findByText("Remaining: 2 of 3")).toBeInTheDocument();
    expectNoReveal();

    await switchToRussian(user, fetch);
    expect(preferences).toEqual({ ...initialPreferences, locale: "ru" });
    await user.click(screen.getByRole("link", { name: "Поиск работы" }));
    await user.click(await screen.findByRole("link", { name: "Подробнее и контакты" }));
    const openLocalizedContacts = await screen.findByRole("button", { name: "Контакты работодателя" });
    expectNoReveal();

    await user.click(openLocalizedContacts);
    expect(await screen.findByRole("button", { name: "Показать: Email" })).toBeEnabled();
    expect(await screen.findByText("Осталось: 2 из 3")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Закрыть контакты" })).toBeInTheDocument();
    expectNoReveal();
  });
});
