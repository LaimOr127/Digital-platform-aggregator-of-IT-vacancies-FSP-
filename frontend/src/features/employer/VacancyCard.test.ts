import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createElement } from "react";
import { describe, expect, it, vi } from "vitest";
import type { Vacancy } from "../../api/types";
import { renderWithApp } from "../../test/render";
import { VacancyCard, vacancyRank } from "./VacancyCard";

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

  it("hides sharing after the vacancy expires", () => {
    renderCard({ ...active, expires_at: inDays(-1) });
    expect(screen.queryByRole("button", { name: "Скопировать ссылку" })).not.toBeInTheDocument();
  });
});
