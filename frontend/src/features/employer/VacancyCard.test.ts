import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createElement } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { session } from "../../api/session";
import type { OnboardingProgress, Vacancy } from "../../api/types";
import { bodyOf, json, renderWithApp, serveRoutes } from "../../test/render";
import { VacancyCard, vacancyRank } from "./VacancyCard";

const auth = vi.hoisted(() => ({ role: "employer" }));
vi.mock("../../auth/AuthProvider", () => ({
  useAuth: () => ({ user: { id: "company-owner", role: auth.role } }),
}));

const tokenFor = (sub: string) => `h.${btoa(JSON.stringify({ sub }))}.s`;

afterEach(() => {
  session.clear();
  auth.role = "employer";
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

const inDays = (days: number) => new Date(Date.now() + days * 86_400_000).toISOString();
const vacancy = (status: Vacancy["status"], expires: string | null) => ({ status, expires_at: expires }) as Vacancy;

describe("vacancyRank", () => {
  it("puts vacancies to renew first and closed ones last", () => {
    const list = [
      vacancy("closed", null),
      vacancy("active", inDays(10)),
      vacancy("blocked", null),
      vacancy("active", inDays(2)),
      vacancy("draft", null),
    ];
    const ranks = [...list].sort((a, b) => vacancyRank(a) - vacancyRank(b)).map((v) => v.status);
    expect(ranks).toEqual(["active", "active", "draft", "closed", "blocked"]);
    expect(vacancyRank(vacancy("active", inDays(2)))).toBe(0);
  });
});

describe("vacancy link", () => {
  const id = "c6d84952-4025-4829-bb4c-b1a390aab23d";
  const active: Vacancy = {
    id, company_id: "c", title: "Разработчик", description: "", status: "active", grade: "junior",
    specialization: null, work_format: "remote", work_formats: ["remote"], city: null,
    salary_min: 80_000, salary_max: 100_000, skills: [], expires_at: inDays(2), created_at: inDays(-1),
  };

  function renderCard(vacancy: Vacancy) {
    return renderWithApp(createElement(VacancyCard, {
      vacancy, canPublish: true, onEdit: vi.fn(), onDelete: vi.fn(), onPreview: vi.fn(),
    }));
  }

  it("copies the active vacancy's URL and displays it when clipboard access fails", async () => {
    const user = userEvent.setup();
    const write = vi.spyOn(navigator.clipboard, "writeText");
    renderCard(active);
    const button = screen.getByRole("button", { name: "Скопировать ссылку" });
    const url = `${window.location.origin}/app/vacancies/${id}`;
    await user.click(button);
    expect(write).toHaveBeenCalledWith(url);
    expect(await screen.findByText("Ссылка на вакансию скопирована")).toBeInTheDocument();
    write.mockRejectedValueOnce(new Error("clipboard blocked"));
    await user.click(button);
    expect(await screen.findByLabelText("Ссылка на вакансию")).toHaveValue(url);
    write.mockRestore();
  });

  it("records the vacancy only after a successful copy and retries without copying again", async () => {
    session.set(tokenFor("company-owner"));
    const endpoint = "/account/onboarding/actions";
    let attempts = 0;
    const fetchMock = serveRoutes({
      [endpoint]: () => ++attempts === 1 ? json({}, 503) : json({
        role: "employer", status: "active", steps: [{ id: "vacancy_link_copied", completed: true }],
      } satisfies OnboardingProgress),
    });
    const user = userEvent.setup();
    const write = vi.spyOn(navigator.clipboard, "writeText").mockRejectedValueOnce(new Error("clipboard blocked"));
    renderCard(active);
    const copy = screen.getByRole("button", { name: "Скопировать ссылку" });
    await user.click(copy);
    expect(await screen.findByLabelText("Ссылка на вакансию")).toBeVisible();
    expect(fetchMock).not.toHaveBeenCalled();

    await user.click(copy);
    expect(await screen.findByText("Ссылка на вакансию скопирована")).toBeInTheDocument();
    expect(await screen.findByRole("alert")).toHaveTextContent("Не удалось обновить обучение.");
    expect(bodyOf(fetchMock, endpoint)).toEqual({ action: "vacancy_link_copied", source_id: id });
    await user.click(screen.getByRole("button", { name: "Повторить" }));
    await waitFor(() => expect(attempts).toBe(2));
    expect(write).toHaveBeenCalledTimes(2);
    expect(copy).toHaveFocus();
  });

  it("does not report a pending copy after another account signs in", async () => {
    session.set(tokenFor("company-owner"));
    const fetchMock = serveRoutes({});
    const user = userEvent.setup();
    let finish!: () => void;
    const clipboard = new Promise<void>(resolve => { finish = resolve; });
    vi.spyOn(navigator.clipboard, "writeText").mockReturnValue(clipboard);
    renderCard(active);
    await user.click(screen.getByRole("button", { name: "Скопировать ссылку" }));
    expect(fetchMock).not.toHaveBeenCalled();

    session.set(tokenFor("other-account"));
    finish();
    expect(await screen.findByText("Ссылка на вакансию скопирована")).toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("does not record the action from an employer card when the active role is candidate", async () => {
    session.set(tokenFor("company-owner"));
    auth.role = "candidate";
    const fetchMock = serveRoutes({});
    const user = userEvent.setup();
    renderCard(active);
    await user.click(screen.getByRole("button", { name: "Скопировать ссылку" }));
    expect(await screen.findByText("Ссылка на вакансию скопирована")).toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("hides sharing after the vacancy expires", () => {
    renderCard({ ...active, expires_at: inDays(-1) });
    expect(screen.queryByRole("button", { name: "Скопировать ссылку" })).not.toBeInTheDocument();
  });

  it("hides sharing without a vacancy source", () => {
    renderCard({ ...active, id: "" });
    expect(screen.queryByRole("button", { name: "Скопировать ссылку" })).not.toBeInTheDocument();
  });
});
