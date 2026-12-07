import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useLocation } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { OnboardingProgress } from "../../api/types";
import { bodyOf, json, renderWithApp, serveRoutes } from "../../test/render";
import { FirstSteps } from "./FirstSteps";

function CurrentRoute() {
  return <output aria-label="Маршрут">{useLocation().pathname}</output>;
}

const facts: Record<OnboardingProgress["role"], OnboardingProgress["steps"]> = {
  candidate: [{ id: "profile_filled", completed: false }, { id: "vacancies_opened", completed: false }],
  employer: [{ id: "vacancy_created", completed: false }, { id: "vacancy_published", completed: false }],
};

afterEach(() => vi.unstubAllGlobals());

describe("first steps", () => {
  it.each([
    ["candidate", "Заполните профиль", "Подберите вакансию", "Посмотреть вакансии", "/app/vacancies"],
    ["employer", "Создайте вакансию", "Опубликуйте вакансию", "Открыть вакансии", "/company"],
  ] as const)("can be skipped and reopened with the keyboard for %s", async (role, first, second, link, path) => {
    let status: OnboardingProgress["status"] = "active";
    const fetchMock = serveRoutes({
      "/account/onboarding": (init) => {
        if (init?.method === "PATCH") status = JSON.parse(String(init.body)).action === "skip" ? "skipped" : "active";
        return json({ role, status, steps: facts[role] } satisfies OnboardingProgress);
      },
    });
    const user = userEvent.setup();
    renderWithApp(<><FirstSteps role={role} userId={role} /><CurrentRoute /><input aria-label="Рабочая форма" /></>);

    expect(screen.queryByRole("heading", { name: first })).not.toBeInTheDocument();
    await user.tab();
    const launch = screen.getByRole("button", { name: "Открыть подсказки" });
    expect(launch).toHaveFocus();
    await user.keyboard("{Enter}");
    expect(screen.getByRole("heading", { name: "Первые шаги" })).toHaveFocus();
    expect(await screen.findByRole("heading", { name: first })).toBeVisible();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();

    const next = screen.getByRole("button", { name: "Следующая подсказка" });
    await user.click(next);
    expect(next).toHaveFocus();
    expect(screen.getByRole("heading", { name: second })).toBeVisible();
    await user.keyboard("{Escape}");
    expect(launch).toHaveFocus();
    expect(launch).toHaveAccessibleName("Продолжить подсказки");

    await user.keyboard("{Enter}");
    await user.click(screen.getByRole("link", { name: link }));
    expect(screen.getByLabelText("Маршрут")).toHaveTextContent(path);
    await user.click(screen.getByRole("button", { name: "Пропустить обучение" }));
    await waitFor(() => expect(launch).toHaveAttribute("aria-expanded", "false"));
    expect(bodyOf(fetchMock, "/account/onboarding")).toEqual({ action: "skip" });
    expect(launch).toHaveFocus();
    await user.tab();
    expect(screen.getByRole("textbox", { name: "Рабочая форма" })).toHaveFocus();
    await user.click(launch);
    expect(await screen.findByRole("heading", { name: first })).toBeVisible();
    expect(bodyOf(fetchMock, "/account/onboarding")).toEqual({ action: "resume" });
  });

  it("retries a failed read and a failed skip without treating tip navigation as a completed step", async () => {
    let reads = 0;
    let writes = 0;
    const progress = { role: "candidate", status: "active", steps: facts.candidate } satisfies OnboardingProgress;
    serveRoutes({
      "/account/onboarding": (init) => {
        if (init?.method === "PATCH") return ++writes === 1 ? json({}, 503) : json({ ...progress, status: "skipped" });
        return ++reads === 1 ? json({}, 503) : json(progress);
      },
    });
    const user = userEvent.setup();
    renderWithApp(<FirstSteps role="candidate" userId="candidate" />);
    await user.click(screen.getByRole("button", { name: "Открыть подсказки" }));
    expect(await screen.findByText("Не удалось загрузить шаги обучения.")).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Повторить" }));
    await user.click(await screen.findByRole("button", { name: "Следующая подсказка" }));
    expect(screen.getByText("Выполнено 0 из 2")).toBeVisible();
    expect(writes).toBe(0);
    await user.click(screen.getByRole("button", { name: "Пропустить обучение" }));
    expect(await screen.findByText("Не удалось обновить обучение.")).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Повторить" }));
    expect(await screen.findByRole("button", { name: "Продолжить подсказки" })).toHaveAttribute("aria-expanded", "false");
    expect(writes).toBe(2);
  });
});
