import { useLocale, type Locale } from "./LocaleProvider";

export function LanguageSelect({ compact = false }: { compact?: boolean }) {
  const { messages, locale, selection, setSelection } = useLocale();
  return (
    <select
      className={`min-h-11 rounded-xl border border-line bg-surface px-2 text-sm ${compact ? "w-16 sm:min-h-9" : "w-full max-w-xs px-3"}`}
      aria-label={messages.common.language}
      value={compact ? locale : selection ?? ""}
      onChange={(event) => setSelection((event.target.value || null) as Locale | null)}
    >
      {!compact && <option value="">{messages.common.automatic}</option>}
      <option value="ru" lang="ru">{compact ? "RU" : "Русский"}</option>
      <option value="en" lang="en">{compact ? "EN" : "English"}</option>
    </select>
  );
}
