import {
  englishLabels, labels, formatDate, formatDateTime, formatSalaryRange, formatYears, SALARY_NOTE,
} from "../lib/format";
import { timeZoneName } from "../features/settings/useAccountPreferences";
import { useLocale } from "./LocaleProvider";

export function useFormats() {
  const { locale, preferences } = useLocale();
  const timeZone = preferences?.value ? timeZoneName(preferences.value.timezone) ?? "UTC" : undefined;
  return {
    labels: locale === "en" ? englishLabels : labels,
    formatDate: (iso: string) => formatDate(iso, locale, timeZone),
    formatDateTime: (iso: string) => formatDateTime(iso, locale, timeZone),
    formatSalaryRange: (min?: number | null, max?: number | null) => formatSalaryRange(min, max, locale),
    formatYears: (years: number) => formatYears(years, locale),
    salaryNote: locale === "en" ? "before tax" : SALARY_NOTE,
  };
}
