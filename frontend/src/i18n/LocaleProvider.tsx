import { createContext, useContext, useEffect, useState, type ReactNode } from "react";
import { en } from "./en";
import { ru } from "./ru";

const dictionary = { ru, en };
export type Locale = keyof typeof dictionary;
const storageKey = "itmatch.locale";

export function supportedLocale(value: string): Locale | null {
  const language = value.toLowerCase().split("-")[0];
  return language === "ru" || language === "en" ? language : null;
}

export function browserLocale(languages: readonly string[] = navigator.languages): Locale {
  for (const language of languages) {
    const locale = supportedLocale(language);
    if (locale) return locale;
  }
  return "ru";
}

function readLocale(): Locale | null {
  try {
    return supportedLocale(localStorage.getItem(storageKey) ?? "");
  } catch {
    return null;
  }
}

const LocaleContext = createContext({
  locale: "ru" as Locale,
  selection: null as Locale | null,
  setSelection: (_value: Locale | null) => {},
});

export function LocaleProvider({ children }: { children: ReactNode }) {
  const [selection, updateSelection] = useState(readLocale);
  const locale = selection ?? browserLocale();

  function setSelection(value: Locale | null) {
    updateSelection(value);
    try {
      if (value) localStorage.setItem(storageKey, value);
      else localStorage.removeItem(storageKey);
    } catch {
      // The choice still applies during this visit when storage is blocked.
    }
  }

  useEffect(() => {
    document.documentElement.lang = locale;
  }, [locale]);

  return <LocaleContext.Provider value={{ locale, selection, setSelection }}>{children}</LocaleContext.Provider>;
}

export function useLocale() {
  const state = useContext(LocaleContext);
  return { ...state, messages: dictionary[state.locale] };
}

export function interpolate(message: string, values: Record<string, string | number>) {
  return message.replace(/\{(\w+)\}/g, (placeholder, key: string) => String(values[key] ?? placeholder));
}
