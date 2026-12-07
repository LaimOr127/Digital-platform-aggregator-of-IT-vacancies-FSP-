import { interpolate, useLocale } from "./LocaleProvider";
import { screenCopyEn } from "./screenCopy.en";

export function useScreenCopy() {
  const { locale } = useLocale();
  return (source: keyof typeof screenCopyEn, values?: Record<string, string | number>): string => {
    const message = locale === "en" ? screenCopyEn[source] : source;
    return values ? interpolate(message, values) : message;
  };
}
