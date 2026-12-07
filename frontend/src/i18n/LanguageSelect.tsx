import { Link } from "react-router";
import { Settings } from "lucide-react";
import { useAuth } from "../auth/AuthProvider";
import { portalPath } from "../auth/portal";
import { buttonClasses } from "../ui/Button";
import { supportedLocale, useLocale } from "./LocaleProvider";

export function LanguageSelect({ compact = false }: { compact?: boolean }) {
  const { messages, selection, setSelection, preferences } = useLocale();
  const user = useAuth().user;
  if (compact && user) {
    return user.role !== "admin" ? (
      <Link to={`${portalPath(user.role)}/settings`} className={buttonClasses("ghost", "sm")} aria-label={messages.common.settings}>
        <Settings className="size-4" aria-hidden />
      </Link>
    ) : null;
  }
  return (
    <select
      className={`min-h-11 rounded-xl border border-line bg-surface px-2 text-sm ${compact ? "w-16 sm:min-h-9" : "w-full max-w-xs px-3"}`}
      aria-label={messages.common.language}
      disabled={Boolean(preferences && (preferences.pending || preferences.readFailed || !preferences.value))}
      value={selection ?? ""}
      onChange={(event) => setSelection(supportedLocale(event.target.value))}
    >
      <option value="">{compact ? messages.common.automaticShort : messages.common.automatic}</option>
      <option value="ru" lang="ru">{compact ? "RU" : "Русский"}</option>
      <option value="en" lang="en">{compact ? "EN" : "English"}</option>
    </select>
  );
}
