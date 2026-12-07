export type Locale = "ru" | "en";
export const storageKey = "itmatch.locale";
const englishHintRegions = new Set(["GB", "US", "AU", "NZ"]);

export function supportedLocale(value: string): Locale | null {
  const language = value.toLowerCase().split("-")[0];
  return language === "ru" || language === "en" ? language : null;
}

export function browserLocale(languages: readonly string[] = globalThis.navigator?.languages ?? []): Locale {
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

export function readGuestLocale(): Locale | null {
  try {
    return supportedLocale(localStorage.getItem(storageKey) ?? "");
  } catch {
    return null;
  }
}

let uiLocale: Locale | undefined;

export function publishRequestLocale(locale: Locale): () => void {
  uiLocale = locale;
  return () => { uiLocale = undefined; };
}

export function requestLocale(): Locale {
  return uiLocale ?? readGuestLocale() ?? browserLocale();
}
