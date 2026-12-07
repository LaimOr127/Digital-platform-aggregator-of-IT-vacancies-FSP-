import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api } from "../../api/client";
import type { AccountPreferences, PreferencesInitializePatch, PreferencesPatch } from "../../api/types";
import { LocaleProvider } from "../../i18n/LocaleProvider";
import { bodyOf, json, renderWithApp, serveRoutes } from "../../test/render";
import { SettingsPage } from "./SettingsPage";

vi.mock("../../auth/AuthProvider", () => ({
  useAuth: () => ({ status: "authenticated", user: { id: "synthetic-user", role: "candidate" } }),
}));

beforeEach(() => vi.spyOn(navigator, "languages", "get").mockReturnValue(["ru-RU"]));
afterEach(() => {
  localStorage.clear();
  document.documentElement.lang = "ru";
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

function device() {
  return renderWithApp(<LocaleProvider><SettingsPage /></LocaleProvider>);
}

describe("account preferences", () => {
  it("uses a regional language hint without transferring it to the account", async () => {
    vi.spyOn(navigator, "languages", "get").mockReturnValue(["fr-GB"]);
    const preferences: AccountPreferences = { locale: null, country: "KZ", currency: "KZT", timezone: "UTC" };
    const calls = serveRoutes({ "/account/preferences": () => json(preferences) });
    device();

    expect(await screen.findByRole("textbox", { name: "Country" })).toHaveValue("KZ");
    expect(screen.getByRole("textbox", { name: "Account currency" })).toHaveValue("KZT");
    expect(screen.getByRole("textbox", { name: "Time zone" })).toHaveValue("UTC");
    expect(screen.getByRole("combobox", { name: "Interface language" })).toHaveValue("");
    expect(bodyOf(calls, "/account/preferences")).toEqual({ initialize: { timezone: expect.any(String) } });
  });

  it("transfers a guest choice atomically and loads it on a fresh device without changing country, currency or explicit UTC", async () => {
    localStorage.setItem("itmatch.locale", "en");
    let preferences: AccountPreferences = { locale: null, country: "KZ", currency: "KZT", timezone: "UTC" };
    const calls = serveRoutes({
      "/account/preferences": (init) => {
        if (init?.method === "PATCH") {
          const { initialize } = JSON.parse(String(init.body)) as PreferencesInitializePatch;
          preferences = { ...preferences, locale: preferences.locale ?? initialize.locale ?? null };
        }
        return json(preferences);
      },
    });
    const first = device();
    expect(await screen.findByRole("heading", { name: "Settings" })).toBeVisible();
    expect(bodyOf(calls, "/account/preferences").initialize).toEqual({ timezone: expect.any(String), locale: "en" });
    first.unmount();

    localStorage.clear();
    device();
    expect(await screen.findByRole("heading", { name: "Settings" })).toBeVisible();
    expect(screen.getByRole("combobox", { name: "Interface language" })).toHaveValue("en");
    expect(screen.getByRole("textbox", { name: "Country" })).toHaveValue("KZ");
    expect(screen.getByRole("textbox", { name: "Account currency" })).toHaveValue("KZT");
    expect(screen.getByRole("textbox", { name: "Time zone" })).toHaveValue("UTC");
    expect(bodyOf(calls, "/account/preferences").initialize).toEqual({ timezone: expect.any(String) });
  });

  it("keeps the confirmed language until a failed write is retried successfully", async () => {
    let preferences: AccountPreferences = { locale: "ru", country: "RU", currency: "RUB", timezone: "Europe/Moscow" };
    let failed = false;
    const calls = serveRoutes({
      "/health": () => json(null, 204),
      "/account/preferences": (init) => {
        if (init?.method === "PATCH") {
          const body = JSON.parse(String(init.body)) as PreferencesPatch | PreferencesInitializePatch;
          if (!("initialize" in body)) {
            if (!failed) {
              failed = true;
              return json({}, 503);
            }
            preferences = { ...preferences, ...body };
          }
        }
        return json(preferences);
      },
    });
    const user = userEvent.setup();
    device();
    const picker = await screen.findByRole("combobox", { name: "Язык интерфейса" });
    await user.selectOptions(picker, "en");
    expect(await screen.findByText("Не удалось сохранить настройки аккаунта.")).toBeVisible();
    expect(picker).toHaveValue("ru");
    await api("GET", "/health");
    expect(new Headers(calls.mock.lastCall?.[1]?.headers).get("Accept-Language")).toBe("ru");
    await user.click(screen.getByRole("button", { name: "Повторить" }));
    expect(await screen.findByRole("status")).toHaveTextContent("Preferences saved");
    expect(bodyOf(calls, "/account/preferences")).toEqual({ locale: "en" });
    expect(screen.getByRole("textbox", { name: "Country" })).toHaveValue("RU");
    expect(screen.getByRole("textbox", { name: "Account currency" })).toHaveValue("RUB");
    await api("GET", "/health");
    expect(new Headers(calls.mock.lastCall?.[1]?.headers).get("Accept-Language")).toBe("en");
  });
});
