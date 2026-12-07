import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { Landing } from "../features/landing/Landing";
import { FirstSteps } from "../features/onboarding/FirstSteps";
import { SettingsPage } from "../features/settings/SettingsPage";
import { formatDateTime, formatSalaryRange, formatYears } from "../lib/format";
import { renderWithApp } from "../test/render";
import { browserLocale, LocaleProvider } from "./LocaleProvider";

vi.mock("../auth/AuthProvider", () => ({ useAuth: () => ({ status: "anonymous", user: null }) }));

afterEach(() => {
  localStorage.clear();
  document.documentElement.lang = "ru";
  vi.restoreAllMocks();
});

describe("interface language", () => {
  it("negotiates supported browser languages and falls back to Russian", () => {
    expect(browserLocale(["zh-Hans", "en-GB", "ru"])).toBe("en");
    expect(browserLocale(["zh-Hans"])).toBe("ru");
  });

  it("persists a manual guest choice and updates the landing and both role guides", async () => {
    vi.spyOn(navigator, "languages", "get").mockReturnValue(["ru-RU"]);
    const user = userEvent.setup();
    const first = renderWithApp(<LocaleProvider><Landing /></LocaleProvider>);
    expect(screen.getByRole("heading", { name: /Хорошая работа/ })).toBeVisible();
    await user.selectOptions(screen.getByRole("combobox", { name: "Язык интерфейса" }), "en");
    expect(screen.getByRole("heading", { name: /A job that fits/ })).toBeVisible();
    expect(document.documentElement).toHaveAttribute("lang", "en");
    first.unmount();

    renderWithApp(
      <LocaleProvider>
        <SettingsPage />
        <FirstSteps role="candidate" />
        <FirstSteps role="employer" />
      </LocaleProvider>,
    );
    expect(screen.getByRole("heading", { name: "Settings" })).toBeVisible();
    expect(screen.getByRole("combobox", { name: "Interface language" })).toHaveValue("en");
    for (const launch of screen.getAllByRole("button", { name: "Open the guide" })) await user.click(launch);
    expect(screen.getByRole("heading", { name: "Fill in your profile" })).toBeVisible();
    expect(screen.getByRole("heading", { name: "Create a job post" })).toBeVisible();
    await user.selectOptions(screen.getByRole("combobox", { name: "Interface language" }), "");
    expect(screen.getByRole("heading", { name: "Настройки" })).toBeVisible();
    expect(document.documentElement).toHaveAttribute("lang", "ru");
  });

  it("formats the source salary currency, dates in the selected zone, and plural units", () => {
    expect(formatSalaryRange(150000, null, "en")).toBe("From RUB\u00a0150,000");
    expect(formatDateTime("2026-10-25T10:30:00Z", "en", "Europe/London")).toMatch(/Oct 25.*10:30 AM/);
    expect(formatDateTime("2026-10-25T10:30:00Z", "ru", "Europe/Moscow")).toMatch(/25 окт.*13:30/);
    expect(formatYears(1, "en")).toBe("1 year");
    expect(formatYears(3.4, "en")).toBe("3.4 years");
  });
});
