import { createContext, useContext, useEffect, useState, type ReactNode } from "react";
import { useAuth } from "../auth/AuthProvider";
import { useAccountPreferences } from "../features/settings/useAccountPreferences";
import { en } from "./en";
import { ru } from "./ru";

const dictionary = { ru, en };
export type Locale = keyof typeof dictionary;
const storageKey = "itmatch.locale";
const englishHintRegions = new Set(["GB", "US", "AU", "NZ"]);

export function supportedLocale(value: string): Locale | null {
  const language = value.toLowerCase().split("-")[0];
  return language === "ru" || language === "en" ? language : null;
}

export function browserLocale(languages: readonly string[] = navigator.languages): Locale {
  let region: string | undefined;
  for (const language of languages) {
    try {
      const tag = new Intl.Locale(language);
      const locale = supportedLocale(tag.language);
      if (locale) return locale;
      region ??= tag.region;
    } catch (error) {
      if (!(error instanceof RangeError)) throw error;
    }
  }
  return region && englishHintRegions.has(region) ? "en" : "ru";
}

function readLocale(): Locale | null {
  try {
    return supportedLocale(localStorage.getItem(storageKey) ?? "");
  } catch {
    return null;
  }
}

const LocaleContext = createContext<{
  locale: Locale;
  selection: Locale | null;
  setSelection: (value: Locale | null) => void;
  preferences?: ReturnType<typeof useAccountPreferences>;
}>({
  locale: "ru" as Locale,
  selection: null,
  setSelection: () => {},
});

export function LocaleProvider({ children }: { children: ReactNode }) {
  const [guest, updateGuest] = useState(readLocale);
  const userId = useAuth().user?.id;

  function setGuest(value: Locale | null) {
    updateGuest(value);
    try {
      if (value) localStorage.setItem(storageKey, value);
      else localStorage.removeItem(storageKey);
    } catch {
      // The choice still applies during this visit when storage is blocked.
    }
  }

  return (
    <LocaleScope key={userId ?? "guest"} userId={userId} guest={guest} setGuest={setGuest}>
      {children}
    </LocaleScope>
  );
}

function LocaleScope({ userId, guest, setGuest, children }: {
  userId?: string;
  guest: Locale | null;
  setGuest: (value: Locale | null) => void;
  children: ReactNode;
}) {
  const preferences = useAccountPreferences(userId, guest);
  const selection = userId ? preferences.value?.locale ?? null : guest;
  const locale = selection ?? browserLocale();

  function setSelection(value: Locale | null) {
    if (userId) preferences.update({ locale: value });
    else setGuest(value);
  }

  useEffect(() => {
    document.documentElement.lang = locale;
    document.title = dictionary[locale].common.documentTitle;
  }, [locale]);

  return (
    <LocaleContext.Provider value={{ locale, selection, setSelection, preferences: userId ? preferences : undefined }}>
      {children}
    </LocaleContext.Provider>
  );
}

export function useLocale() {
  const state = useContext(LocaleContext);
  return { ...state, messages: dictionary[state.locale] };
}

export function interpolate(message: string, values: Record<string, string | number>) {
  return message.replace(/\{(\w+)\}/g, (placeholder, key: string) => String(values[key] ?? placeholder));
}
