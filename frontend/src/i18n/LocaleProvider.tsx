import { createContext, useContext, useEffect, useLayoutEffect, useState, type ReactNode } from "react";
import { useAuth } from "../auth/AuthProvider";
import { useAccountPreferences } from "../features/settings/useAccountPreferences";
import { en } from "./en";
import { browserLocale, publishRequestLocale, readGuestLocale, storageKey, type Locale } from "./locale";
import { ru } from "./ru";

export { browserLocale, supportedLocale, type Locale } from "./locale";

const dictionary = { ru, en };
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
  const [guest, updateGuest] = useState(readGuestLocale);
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

  // Publish the committed language before auth and query startup effects can send requests.
  useLayoutEffect(() => publishRequestLocale(locale), [locale]);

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
