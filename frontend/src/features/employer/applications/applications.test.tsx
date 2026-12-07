import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { LocaleProvider } from "../../../i18n/LocaleProvider";
import { bodyOf, json, renderWithApp, serveRoutes } from "../../../test/render";
import { ApplicationsPage } from "./ApplicationsPage";
import { InvitationDialog } from "./InvitationDialog";

vi.mock("../../../auth/AuthProvider", () => ({ useAuth: () => ({ user: null }) }));

const response = {
  id: "r1",
  direction: "response",
  status: "viewed",
  vacancy_id: "v1",
  title: "Backend",
  description: "",
  grade: "middle",
  work_format: "remote",
  city: null,
  salary_min: 200000,
  salary_max: 300000,
  message: "Хочу к вам",
  decline_reason: null,
  expires_at: "2099-01-01T00:00:00Z",
  viewed_at: null,
  responded_at: null,
  created_at: "2026-10-05T09:00:00Z",
  contact_method: null,
  contacts_available: true,
  candidate: null,
};
const vacancy = {
  id: "v1",
  company_id: "c1",
  title: "Backend-разработчик",
  description: "Платёжная платформа",
  grade: "senior",
  specialization: "backend",
  work_format: "hybrid",
  city: "Казань",
  salary_min: 300000,
  salary_max: 400000,
  status: "active",
  expires_at: null,
  created_at: "2026-10-01T00:00:00Z",
  skills: [],
};
const company = { id: "c1", name: "ООО", inn: null, website: null, status: "approved", created_at: "", contact_telegram: "@hr" };
const card = { anon_id: "abcdef12-0000-0000-0000-000000000000", category: null };

afterEach(() => {
  vi.unstubAllGlobals();
  localStorage.removeItem("itmatch.locale");
  document.documentElement.lang = "ru";
});

describe("employer contact flow", () => {
  it.each([
    ["ru", "Отклики", "Кандидат #ABCDEF", "Показать контакты"],
    ["en", "Applications", "Candidate #ABCDEF", "Show contact details"],
  ])("localizes the anonymous candidate label in %s and preserves candidate content", async (locale, filter, label, reveal) => {
    localStorage.setItem("itmatch.locale", locale);
    serveRoutes({
      "/employer/applications": () => json({ items: [{ ...response, candidate: card }], next_cursor: null }),
      "/employer/vacancies": () => json({ items: [], next_cursor: null }),
      "/employer/applications/r1/contacts": () => json({ full_name: "Анна", telegram: "@anna" }),
    });
    renderWithApp(<LocaleProvider><ApplicationsPage /></LocaleProvider>);
    await userEvent.click(screen.getByRole("radio", { name: filter }));
    expect(await screen.findByText(label)).toBeVisible();
    expect(screen.getByText(/Хочу к вам/)).toBeVisible();
    expect(screen.queryByText("Анна")).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: reveal }));
    expect(await screen.findByText("Анна")).toBeVisible();
    expect(screen.getByText("@anna")).toBeVisible();
  });

  it("answers a response with a contact and reveals candidate contacts", async () => {
    const fetchMock = serveRoutes({
      "/employer/applications": () => json({ items: [response], next_cursor: null }),
      "/employer/vacancies": () => json({ items: [vacancy], next_cursor: null }),
      "/employer/applications/r1/accept": () => json({ ...response, status: "accepted" }),
      "/employer/applications/r1/contacts": () => json({ full_name: "Анна", phone: null, telegram: "@anna", email: null }),
    });
    renderWithApp(<ApplicationsPage />);
    await userEvent.click(await screen.findByRole("radio", { name: "Отклики" }));
    expect(await screen.findByText("Письмо кандидата: Хочу к вам")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Показать контакты" }));
    expect(await screen.findByText("@anna")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Ответить и дать контакт" }));
    const dialog = screen.getByRole("dialog");
    await userEvent.type(within(dialog).getByLabelText(/Как кандидату связаться/), "hr@naim.ru");
    await userEvent.click(within(dialog).getByRole("button", { name: "Отправить" }));
    expect(await screen.findByText("Кандидат получит ваш контакт")).toBeInTheDocument();
    expect(bodyOf(fetchMock, "/employer/applications/r1/accept")).toEqual({ contact_method: "hr@naim.ru" });
  });

  it("filters responses by vacancy and shows the confirmed test separately from the vacancy grade", async () => {
    const fetchMock = serveRoutes({
      "/employer/vacancies": () => json({ items: [vacancy], next_cursor: null }),
      "/employer/applications": () =>
        json({
          items: [
            { ...response, candidate: { ...card, category: { title: "Backend · Junior" }, assessment_score: 84 } },
            { ...response, id: "r2", candidate: { ...card, assessment_score: null } },
            { ...response, id: "r3" },
          ],
          next_cursor: null,
        }),
    });
    const user = userEvent.setup();
    renderWithApp(<ApplicationsPage />);
    await user.click(screen.getByRole("radio", { name: "Отклики" }));
    await screen.findByRole("option", { name: "Backend-разработчик" });
    await user.selectOptions(screen.getByRole("combobox", { name: "Вакансия" }), "v1");
    expect(await screen.findByText("Подтверждённый тест: Backend · Junior · 84 из 100")).toBeInTheDocument();
    expect(screen.getByText("Подтверждённого результата теста пока нет.")).toBeInTheDocument();
    expect(screen.getByText("Кандидат скрыл профиль из каталога")).toBeInTheDocument();
    const requests = fetchMock.mock.calls.map(([url]) => new URL(url, "https://test.invalid"));
    expect(requests.some(({ pathname, searchParams }) =>
      pathname.endsWith("/employer/applications") &&
      searchParams.get("direction") === "response" &&
      searchParams.get("vacancy_id") === "v1",
    )).toBe(true);
  });

  it("prefills the invitation from the vacancy and company contacts", async () => {
    const fetchMock = serveRoutes({ "/employer/applications": () => json({ ...response, direction: "invitation" }, 201) });
    renderWithApp(
      <InvitationDialog candidate={card as never} vacancies={[vacancy as never]} vacancyId="v1" company={company as never} onClose={() => undefined} />,
    );
    expect(screen.getByLabelText("Должность")).toHaveValue("Backend-разработчик");
    expect(screen.getByLabelText("Как связаться с вами")).toHaveValue("@hr");
    await userEvent.click(screen.getByRole("button", { name: "Отправить приглашение" }));
    expect(await screen.findByText(/Приглашение отправлено/)).toBeInTheDocument();
    expect(bodyOf(fetchMock, "/employer/applications")).toMatchObject({
      anon_id: card.anon_id,
      vacancy_id: "v1",
      grade: "senior",
      salary_min: 300000,
      salary_max: 400000,
      contact_method: "@hr",
    });
  });
});
