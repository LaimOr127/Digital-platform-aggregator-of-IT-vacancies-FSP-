import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { Route, Routes } from "react-router";
import { session } from "../../../api/session";
import type { OnboardingProgress } from "../../../api/types";
import { bodyOf, json, renderWithApp, serveRoutes } from "../../../test/render";
import { ApplicationsInbox } from "./ApplicationsInbox";
import { VacancyBoard } from "./VacancyBoard";

vi.mock("../../../auth/AuthProvider", () => ({
  useAuth: () => ({ user: { id: "candidate-owner", role: "candidate" } }),
}));

const company = { name: "ООО Найм", industry: "Финтех", website: null, description: "Платежи" };
const invitation = {
  id: "a1",
  direction: "invitation",
  status: "viewed",
  vacancy_id: null,
  title: "Backend-разработчик",
  description: "Команда платформы",
  grade: "middle",
  work_format: "remote",
  city: null,
  salary_min: 250000,
  salary_max: 320000,
  message: "",
  decline_reason: null,
  expires_at: "2099-01-01T00:00:00Z",
  viewed_at: "2026-10-05T10:00:00Z",
  responded_at: null,
  created_at: "2026-10-05T09:00:00Z",
  company,
  contact_method: "Telegram @hr",
};
const vacancy = {
  id: "v1",
  title: "QA-инженер",
  description: "",
  specialization: "qa",
  grade: "junior",
  work_format: "office",
  work_formats: ["office"],
  city: "Казань",
  salary_min: 100000,
  salary_max: 150000,
  skills: ["Автотесты"],
  expires_at: null,
  company,
  match: { score: 64, summary: "", factors: [] },
  application_status: null,
};
const vacancyId = "c6d84952-4025-4829-bb4c-b1a390aab23d";
const vacancyRoute = `/app/vacancies/${vacancyId}`;
const vacancyEndpoint = `/candidate/vacancies/${vacancyId}`;
const answeredResponse = {
  ...invitation,
  id: "39b11514-dd41-422e-a3b8-387540471d1a",
  vacancy_id: vacancyId,
  direction: "response",
  status: "accepted",
  responded_at: "2026-10-06T09:00:00Z",
  contact_method: "example@example.org",
};

function renderVacancyLink(path = vacancyRoute) {
  return renderWithApp(
    <Routes><Route path="/app/vacancies/:vacancyId?" element={<VacancyBoard />} /></Routes>,
    path,
  );
}

afterEach(() => {
  session.clear();
  vi.unstubAllGlobals();
});

describe("candidate contact flow", () => {
  it("opens the shared vacancy, shows the description and refreshes the response status", async () => {
    let status: string | null = null;
    const fetchMock = serveRoutes({
      [vacancyEndpoint]: () => json({
        ...vacancy, id: vacancyId, description: "Настроить автотесты API", application_status: status,
      }),
      [`${vacancyEndpoint}/respond`]: () => {
        status = "sent";
        return json({ ...invitation, direction: "response" }, 201);
      },
    });
    renderVacancyLink();
    expect(await screen.findByText("Настроить автотесты API")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Пройти тест" })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Откликнуться" }));
    await userEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Откликнуться" }));
    expect(await screen.findByText("Отклик отправлен")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Откликнуться" })).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Пройти тест" })).toHaveAttribute("href", "/app/assessment");
    expect(bodyOf(fetchMock, `${vacancyEndpoint}/respond`)).toEqual({ message: "" });
  });

  it("offers a way back to the board when the shared vacancy is closed", async () => {
    serveRoutes({});
    renderVacancyLink();
    expect(await screen.findByText("Вакансия недоступна")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Все вакансии" })).toHaveAttribute("href", "/app/vacancies");
  });

  it("offers the profile with a return link when a candidate has no contacts", async () => {
    serveRoutes({
      [vacancyEndpoint]: () => json({ ...vacancy, id: vacancyId }),
      [`${vacancyEndpoint}/respond`]: () =>
        json({ error: { code: "contacts_required", message: "добавьте контакт" } }, 409),
    });
    renderVacancyLink();
    await userEvent.click(await screen.findByRole("button", { name: "Откликнуться" }));
    await userEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Откликнуться" }));
    expect(await screen.findByRole("link", { name: "Добавить контакты" })).toHaveAttribute(
      "href", `/app?next=${encodeURIComponent(vacancyRoute)}`,
    );
  });

  it("shows the offer terms and accepts with explicit consent", async () => {
    const fetchMock = serveRoutes({
      "/candidate/applications": () => json({ items: [invitation], next_cursor: null }),
      "/candidate/applications/a1/accept": () => json({ ...invitation, status: "accepted" }),
    });
    renderWithApp(<ApplicationsInbox direction="invitation" />);
    expect(await screen.findByText("Просмотрено")).toBeInTheDocument();
    expect(screen.getByText("Telegram @hr")).toBeInTheDocument();
    expect(screen.getByText(/250.000/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Принять" }));
    const dialog = screen.getByRole("dialog");
    expect(within(dialog).getByText(/получит ваше имя и контакты/)).toBeInTheDocument();
    await userEvent.click(within(dialog).getByRole("button", { name: "Принять и передать контакты" }));
    expect(fetchMock.mock.calls.some(([url]) => String(url).endsWith("/candidate/applications/a1/accept"))).toBe(true);
  });

  it("shows the candidate's own cover letter in responses", async () => {
    serveRoutes({
      "/candidate/applications": () =>
        json({ items: [{ ...invitation, direction: "response", status: "sent", message: "Готова к собеседованию" }], next_cursor: null }),
    });
    renderWithApp(<ApplicationsInbox direction="response" />);
    expect(await screen.findByText("Ваше письмо: Готова к собеседованию")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Отозвать отклик" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Пройти тест" })).toHaveAttribute("href", "/app/assessment");
  });

  it("records only a displayed reply and keeps it visible when recording fails", async () => {
    session.set(`h.${btoa(JSON.stringify({ sub: "candidate-owner" }))}.s`);
    let attempts = 0;
    const endpoint = "/account/onboarding/actions";
    const fetchMock = serveRoutes({
      "/candidate/applications": () => json({ items: [answeredResponse], next_cursor: null }),
      [endpoint]: () => {
        expect(screen.getByText(/example@example.org/)).toBeVisible();
        return ++attempts === 1
          ? json({}, 503)
          : json({
              role: "candidate", status: "active", steps: [{ id: "application_answer_opened", completed: true }],
            } satisfies OnboardingProgress);
      },
    });
    renderWithApp(<ApplicationsInbox direction="response" />);
    const reply = await screen.findByText("Ответ компании");
    expect(screen.getByText("Ответ получен")).toBeVisible();
    expect(screen.getByText(/example@example.org/)).not.toBeVisible();
    expect(bodyOf(fetchMock, endpoint)).toBeNull();

    const user = userEvent.setup();
    await user.click(reply);
    expect(reply).toHaveFocus();
    expect(screen.getByText(/example@example.org/)).toBeVisible();
    expect(await screen.findByRole("alert")).toHaveTextContent("Не удалось обновить обучение.");
    expect(bodyOf(fetchMock, endpoint)).toEqual({ action: "application_answer_opened", source_id: answeredResponse.id });
    await user.click(screen.getByRole("button", { name: "Повторить" }));
    await waitFor(() => expect(attempts).toBe(2));
    expect(reply).toHaveFocus();
    expect(screen.getByText(/example@example.org/)).toBeVisible();

    await user.click(reply);
    expect(reply).toHaveFocus();
    expect(screen.getByText(/example@example.org/)).not.toBeVisible();
    expect(attempts).toBe(2);
  });

  it("discloses historical reply contents without recording the onboarding action", async () => {
    session.set(`h.${btoa(JSON.stringify({ sub: "candidate-owner" }))}.s`);
    const fetchMock = serveRoutes({
      "/candidate/applications": () => json({
        items: [
          { ...answeredResponse, responded_at: null },
          {
            ...answeredResponse,
            id: "b2",
            title: "Исторический отказ",
            status: "declined",
            responded_at: null,
            contact_method: null,
            decline_reason: "Вакансия закрыта",
          },
        ],
        next_cursor: null,
      }),
    });
    renderWithApp(<ApplicationsInbox direction="response" />);
    const replies = await screen.findAllByText("Ответ компании");
    const user = userEvent.setup();
    for (const [index, { content, status }] of [
      { content: "Как связаться: example@example.org", status: "Принято" },
      { content: "Причина отказа: Вакансия закрыта", status: "Отклонено" },
    ].entries()) {
      const reply = replies[index];
      const details = reply.closest("details")!;
      const panel = within(details);
      expect(panel.getByText(content)).not.toBeVisible();
      const toggled = new Promise<void>((resolve) => {
        details.addEventListener("toggle", () => resolve(), { once: true });
      });
      await user.click(reply);
      await toggled;
      expect(panel.getByText(content)).toBeVisible();
      expect(panel.getByText(status)).toBeVisible();
      expect(reply).toHaveFocus();
    }
    expect(bodyOf(fetchMock, "/account/onboarding/actions")).toBeNull();
  });

  it("offers no reply disclosure for pending responses or rows without a date or reply contents", async () => {
    session.set(`h.${btoa(JSON.stringify({ sub: "candidate-owner" }))}.s`);
    const fetchMock = serveRoutes({
      "/candidate/applications": () => json({
        items: [
          { ...answeredResponse, title: "Ожидающий отклик", status: "viewed", responded_at: null, contact_method: null },
          { ...answeredResponse, id: "b2", title: "Пустой ответ", responded_at: null, contact_method: null },
        ],
        next_cursor: null,
      }),
    });
    renderWithApp(<ApplicationsInbox direction="response" />);
    expect(await screen.findByRole("heading", { name: "Ожидающий отклик" })).toBeVisible();
    expect(screen.getByRole("heading", { name: "Пустой ответ" })).toBeVisible();
    expect(screen.queryByText("Ответ компании")).not.toBeInTheDocument();
    expect(bodyOf(fetchMock, "/account/onboarding/actions")).toBeNull();
  });

  it("responds to a vacancy with a cover letter", async () => {
    const fetchMock = serveRoutes({
      "/candidate/vacancies": () => json({ items: [vacancy], next_cursor: null }),
      "/candidate/vacancies/v1/respond": () => json({ ...invitation, direction: "response" }, 201),
    });
    renderWithApp(<VacancyBoard />);
    expect(await screen.findByText("64%", { exact: false })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Откликнуться" }));
    await userEvent.type(screen.getByLabelText(/Сопроводительное письмо/), "Готова");
    await userEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Откликнуться" }));
    expect(await screen.findByText("Отклик отправлен")).toBeInTheDocument();
    expect(bodyOf(fetchMock, "/candidate/vacancies/v1/respond")).toEqual({ message: "Готова" });
  });

  it("reports a suspicious vacancy to the moderator", async () => {
    const fetchMock = serveRoutes({
      "/candidate/vacancies": () => json({ items: [vacancy], next_cursor: null }),
      "/candidate/vacancies/v1/complaint": () => new Response(null, { status: 204 }),
    });
    renderWithApp(<VacancyBoard />);
    await userEvent.click(await screen.findByRole("button", { name: "Пожаловаться" }));
    const dialog = screen.getByRole("dialog");
    await userEvent.selectOptions(within(dialog).getByLabelText("Причина"), "salary");
    await userEvent.type(within(dialog).getByLabelText(/Подробности/), "В тексте другая сумма");
    await userEvent.click(within(dialog).getByRole("button", { name: "Отправить жалобу" }));
    expect(await screen.findByText("Жалоба отправлена модератору")).toBeInTheDocument();
    expect(bodyOf(fetchMock, "/candidate/vacancies/v1/complaint")).toEqual({ reason: "salary", comment: "В тексте другая сумма" });
  });

  it("disables the response button and explains why when the company already has one", async () => {
    const blocked = { ...vacancy, respond_blocked: "Вы уже откликнулись в эту компанию — дождитесь ответа" };
    serveRoutes({ "/candidate/vacancies": () => json({ items: [blocked], next_cursor: null }) });
    renderWithApp(<VacancyBoard />);
    expect(await screen.findByRole("button", { name: "Откликнуться" })).toBeDisabled();
    expect(screen.getByText("Вы уже откликнулись в эту компанию — дождитесь ответа")).toBeInTheDocument();
  });
});
