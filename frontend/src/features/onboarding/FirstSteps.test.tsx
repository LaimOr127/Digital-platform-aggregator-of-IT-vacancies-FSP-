import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useLocation } from "react-router";
import { describe, expect, it } from "vitest";
import { renderWithApp } from "../../test/render";
import { FirstSteps } from "./FirstSteps";

function CurrentRoute() {
  return <output aria-label="Маршрут">{useLocation().pathname}</output>;
}

describe("first steps", () => {
  it.each([
    ["candidate", "Заполните профиль", "Подберите вакансию", "Посмотреть вакансии", "/app/vacancies"],
    ["employer", "Создайте вакансию", "Опубликуйте вакансию", "Открыть вакансии", "/company"],
  ] as const)("can be skipped and reopened with the keyboard for %s", async (role, first, second, link, path) => {
    const user = userEvent.setup();
    renderWithApp(<><FirstSteps role={role} /><CurrentRoute /><input aria-label="Рабочая форма" /></>);

    expect(screen.queryByRole("heading", { name: first })).not.toBeInTheDocument();
    await user.tab();
    const launch = screen.getByRole("button", { name: "Открыть подсказки" });
    expect(launch).toHaveFocus();
    await user.keyboard("{Enter}");
    expect(screen.getByRole("heading", { name: "Первые шаги" })).toHaveFocus();
    expect(screen.getByRole("heading", { name: first })).toBeVisible();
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
    expect(launch).toHaveFocus();
    await user.tab();
    expect(screen.getByRole("textbox", { name: "Рабочая форма" })).toHaveFocus();
    await user.click(launch);
    expect(screen.getByRole("heading", { name: first })).toBeVisible();
  });
});
