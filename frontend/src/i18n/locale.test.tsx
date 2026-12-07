import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { Landing } from "../features/landing/Landing";
import { FirstSteps } from "../features/onboarding/FirstSteps";
import { SettingsPage } from "../features/settings/SettingsPage";
import { formatDateTime, formatSalaryRange, formatYears } from "../lib/format";
import { json, renderWithApp, serveRoutes } from "../test/render";
import { browserLocale, LocaleProvider } from "./LocaleProvider";

vi.mock("../auth/AuthProvider", () => ({ useAuth: () => ({ status: "anonymous", user: null }) }));

afterEach(() => {
  localStorage.clear();
  document.documentElement.lang = "ru";
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("interface language", () => {
  it("negotiates supported browser languages and falls back to Russian", () => {
    expect(browserLocale(["zh-Hans", "en-GB", "ru"])).toBe("en");
    expect(browserLocale(["zh-Hans"])).toBe("ru");
    expect(browserLocale(["fr-GB", "ru-RU"])).toBe("ru");
  });

  it("uses the first explicitly declared region if no browser language is supported", () => {
    for (const language of ["fr-GB", "es-US", "fr-Latn-au", "fr-NZ"]) {
      expect(browserLocale([language])).toBe("en");
    }
    expect(browserLocale(["fr-FR", "de-GB"])).toBe("ru");
    for (const language of ["fr-XX", "fr-CA", "fr-GB-@", "fr-u-rg-gbzzzz", "fr-x-gb"]) {
      expect(browserLocale([language])).toBe("ru");
    }
  });

  it("respects a manual choice over the regional hint and returns to an unsaved hint in automatic mode", async () => {
    vi.spyOn(navigator, "languages", "get").mockReturnValue(["fr-GB"]);
    localStorage.setItem("itmatch.locale", "ru");
    const user = userEvent.setup();
    const landing = renderWithApp(<LocaleProvider><Landing /></LocaleProvider>);
    expect(screen.getByRole("heading", { name: /Хорошая работа/ })).toBeVisible();
    await user.selectOptions(screen.getByRole("combobox", { name: "Язык интерфейса" }), "");
    expect(screen.getByRole("heading", { name: /A job that fits/ })).toBeVisible();
    expect(screen.getByRole("combobox", { name: "Interface language" })).toHaveValue("");
    expect(localStorage.getItem("itmatch.locale")).toBeNull();
    landing.unmount();

    renderWithApp(<LocaleProvider><Landing /></LocaleProvider>);
    expect(screen.getByRole("heading", { name: /A job that fits/ })).toBeVisible();
    expect(localStorage.getItem("itmatch.locale")).toBeNull();
  });

  it("can explicitly choose the language already provided by the browser", async () => {
    vi.spyOn(navigator, "languages", "get").mockReturnValue(["en-GB"]);
    const user = userEvent.setup();
    renderWithApp(<LocaleProvider><Landing /></LocaleProvider>);
    const picker = screen.getByRole("combobox", { name: "Interface language" });
    expect(picker).toHaveValue("");
    await user.selectOptions(picker, "en");
    expect(localStorage.getItem("itmatch.locale")).toBe("en");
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

    const settings = renderWithApp(
      <LocaleProvider>
        <SettingsPage />
      </LocaleProvider>,
    );
    expect(screen.getByRole("heading", { name: "Settings" })).toBeVisible();
    expect(screen.getByRole("combobox", { name: "Interface language" })).toHaveValue("en");
    settings.unmount();
    for (const [role, id, title] of [
      ["candidate", "profile_filled", "Fill in your profile"],
      ["employer", "vacancy_created", "Create a job post"],
    ] as const) {
      serveRoutes({ "/account/onboarding": () => json({ role, status: "active", steps: [{ id, completed: false }] }) });
      const guide = renderWithApp(<LocaleProvider><FirstSteps role={role} userId={role} /></LocaleProvider>);
      await user.click(screen.getByRole("button", { name: "Open the guide" }));
      expect(await screen.findByRole("heading", { name: title })).toBeVisible();
      guide.unmount();
    }
    renderWithApp(<LocaleProvider><SettingsPage /></LocaleProvider>);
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
