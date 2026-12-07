import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { EmployerInterview } from "../../api/types";
import { LanguageSelect } from "../../i18n/LanguageSelect";
import { LocaleProvider } from "../../i18n/LocaleProvider";
import { bodyOf, json, renderWithApp, serveRoutes } from "../../test/render";
import { InterviewsInbox } from "../candidate/interviews/InterviewsInbox";
import { MatchPanel } from "../employer/catalog/MatchPanel";
import { InterviewsPage } from "../employer/interviews/InterviewsPage";

vi.mock("../../auth/AuthProvider", () => ({ useAuth: () => ({ user: null }) }));

const hours = (h: number) => new Date(Date.now() + h * 3_600_000).toISOString();

const base: EmployerInterview = {
  id: "i1",
  status: "invited",
  result: null,
  company_name: "ООО Найм",
  vacancy_title: "Backend",
  vacancy_id: "v1",
  slots: [hours(-2), hours(3), hours(27)],
  duration_minutes: 60,
  scheduled_at: null,
  format: "online",
  location: "https://meet.example.org/x",
  interviewer: "Иван, CTO",
  message: "",
  decline_reason: null,
  feedback: null,
  expires_at: hours(48),
  responded_at: null,
  completed_at: null,
  created_at: hours(-5),
  offer_id: null,
  candidate: null,
};

afterEach(() => {
  vi.unstubAllGlobals();
  localStorage.removeItem("itmatch.locale");
  document.documentElement.lang = "ru";
});

describe("match panel", () => {
  it("localizes the score label and keeps the supplied match explanation", async () => {
    localStorage.setItem("itmatch.locale", "ru");
    const summary = "Грейд подтверждён тестом";
    renderWithApp(
      <LocaleProvider>
        <LanguageSelect />
        <MatchPanel match={{ score: 82, summary, factors: [{ key: "skills", label: "Навыки", weight: 40, share: 0.75, detail: "3 из 4" }] }} />
      </LocaleProvider>,
    );
    expect(screen.getByText("82%").parentElement).toHaveTextContent("82% соответствия");
    expect(screen.queryByText("3 из 4")).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /Почему/ }));
    expect(screen.getByText("30 из 40")).toBeInTheDocument();
    expect(screen.getByText("3 из 4")).toBeInTheDocument();
    await userEvent.selectOptions(screen.getByRole("combobox", { name: "Язык интерфейса" }), "en");
    expect(screen.getByText("82%").parentElement).toHaveTextContent("82% match");
    expect(screen.getByText("30 of 40")).toBeInTheDocument();
    expect(screen.getByText(summary)).toBeInTheDocument();
    expect(screen.getByText("Навыки")).toBeInTheDocument();
    expect(screen.getByText("3 из 4")).toBeInTheDocument();
  });

  it("under a vacancy shows why this place and what does not affect it", async () => {
    const factor = (key: string, weight: number, detail: string) => ({ key, label: key, weight, share: 1, detail });
    renderWithApp(
      <MatchPanel
        kind="need"
        match={{
          score: 70,
          summary: "Грейд Middle подтверждён тестом и совпадает с вакансией",
          factors: [factor("category", 0, "совпадает"), factor("assessment", 60, "тест"), factor("skills", 0, "Python")],
        }}
      />,
    );
    expect(screen.getByText(/под вакансию/)).toBeInTheDocument();
    expect(screen.getByText("Грейд Middle подтверждён тестом и совпадает с вакансией")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /Почему/ }));
    expect(screen.getByText(/группа в выдаче/)).toBeInTheDocument();
    expect(screen.getByText(/на место в выдаче не влияет/)).toBeInTheDocument();
    expect(screen.getByText("Python")).toBeInTheDocument();
  });
});

it.each([
  ["candidate", InterviewsInbox],
  ["employer", InterviewsPage],
] as const)("localizes the scheduled duration in the %s portal", async (role, Page) => {
  localStorage.setItem("itmatch.locale", "en");
  const scheduled = { ...base, status: "scheduled", scheduled_at: base.slots[1] };
  serveRoutes({ [`/${role}/interviews`]: () => json({ items: [scheduled], next_cursor: null }) });
  renderWithApp(<LocaleProvider><LanguageSelect /><Page /></LocaleProvider>);
  await userEvent.click(screen.getByRole("radio", { name: "Scheduled" }));
  expect(await screen.findByText(/ · 60 min$/)).toBeVisible();
  expect(screen.getByText(base.interviewer)).toBeVisible();
  await userEvent.selectOptions(screen.getByRole("combobox", { name: "Interface language" }), "ru");
  expect(screen.getByText(/ · 60 мин$/)).toBeVisible();
  expect(screen.getByText(base.interviewer)).toBeVisible();
});

describe("candidate interviews", () => {
  it("offers only future slots and confirms the chosen one", async () => {
    const mock = serveRoutes({
      "/candidate/interviews": () => json({ items: [base], next_cursor: null }),
      "/candidate/interviews/i1/accept": () => json({ ...base, status: "scheduled" }),
    });
    renderWithApp(<InterviewsInbox />);
    await screen.findByRole("button", { name: "Подтвердить время" });
    const radios = screen.getAllByRole("radio", { name: /мин$/ });
    expect(radios).toHaveLength(2); // прошедший вариант не предлагается
    await userEvent.click(radios[1]);
    await userEvent.click(screen.getByRole("button", { name: "Подтвердить время" }));
    expect(bodyOf(mock, "/accept")).toEqual({ slot: base.slots[2] });
  });
});

describe("employer interviews", () => {
  it("shows the next step for each status", async () => {
    const held = { ...base, id: "h", status: "scheduled" as const, scheduled_at: hours(-1) };
    const passed = { ...base, id: "p", status: "completed" as const, result: "passed" as const };
    const offered = { ...passed, id: "o", offer_id: "off1" };
    serveRoutes({ "/employer/interviews": () => json({ items: [base, held, passed, offered], next_cursor: null }) });
    renderWithApp(<InterviewsPage />);
    const rows = await screen.findAllByRole("article");
    expect(within(rows[0]).getByRole("button", { name: "Отменить" })).toBeInTheDocument();
    expect(within(rows[0]).queryByRole("button", { name: "Отметить итог" })).not.toBeInTheDocument();
    expect(within(rows[1]).getByRole("button", { name: "Отметить итог" })).toBeInTheDocument();
    expect(within(rows[2]).getByRole("button", { name: "Отправить оффер" })).toBeInTheDocument();
    expect(within(rows[3]).getByRole("link", { name: /Оффер отправлен/ })).toHaveAttribute("href", "/company/offers");
  });
});
