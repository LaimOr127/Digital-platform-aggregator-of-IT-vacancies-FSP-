import {
  englishLabels, labels, formatDate, formatDateTime, formatSalaryRange, formatYears, SALARY_NOTE,
} from "../lib/format";
import { useLocale } from "./LocaleProvider";

export function useFormats() {
  const { locale } = useLocale();
  return {
    labels: locale === "en" ? englishLabels : labels,
    formatDate: (iso: string) => formatDate(iso, locale),
    formatDateTime: (iso: string) => formatDateTime(iso, locale),
    formatSalaryRange: (min?: number | null, max?: number | null) => formatSalaryRange(min, max, locale),
    formatYears: (years: number) => formatYears(years, locale),
    salaryNote: locale === "en" ? "before tax" : SALARY_NOTE,
  };
}
