import { LanguageSelect } from "../../i18n/LanguageSelect";
import { useLocale } from "../../i18n/LocaleProvider";
import { PageHeader } from "../../ui/AppShell";
import { Card } from "../../ui/Card";

export function SettingsPage() {
  const { messages: { common } } = useLocale();
  return (
    <>
      <PageHeader title={common.settings} />
      <Card className="max-w-xl">
        <h2 className="mb-2 font-semibold">{common.language}</h2>
        <p className="mb-4 text-sm text-muted">{common.languageLocal}</p>
        <LanguageSelect />
      </Card>
    </>
  );
}
