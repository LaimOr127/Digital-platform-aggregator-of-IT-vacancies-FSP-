// Приватность: что из анонимной карточки видит работодатель. Сохраняется сразу.
import { useScreenCopy } from "../../i18n/useScreenCopy";
import type { Profile } from "../../api/types";
import { useAuth } from "../../auth/AuthProvider";
import { fspEnabled } from "../../lib/deployment";
import { useFormats } from "../../i18n/useFormats";
import { Card, CardTitle } from "../../ui/Card";
import { Switch } from "../../ui/form";
import { useAction } from "../../ui/useAction";
import { useUpdateProfile } from "./hooks";

const OPTIONS = [
  { field: "show_salary", label: "Ожидания по зарплате", description: "Скрытые ожидания не влияют на подбор" },
  { field: "show_fsp", label: "Достижения ФСП", description: "Уровень подтверждения виден всегда" },
  { field: "show_about", label: "Раздел «О себе»", description: "Текст не участвует в подборе, если скрыт" },
] as const;

export function PrivacyCard({ profile }: { profile: Profile }) {
  const t = useScreenCopy();
  const { formatDate } = useFormats();
  const update = useUpdateProfile();
  const run = useAction();
  const consentAt = useAuth().user?.consent_at;
  return (
    <Card>
      <CardTitle>{t("Что видит работодатель")}</CardTitle>
      <p className="mt-1 text-sm text-muted">{t("Имя и контакты — только после того, как вы примете приглашение или откликнетесь.")}</p>
      <div className="mt-4 flex flex-col gap-4">
        {OPTIONS.filter((o) => fspEnabled || o.field !== "show_fsp").map((o) => (
          <Switch
            key={o.field}
            label={t(o.label)}
            description={t(o.description)}
            checked={profile[o.field]}
            disabled={update.isPending}
            onChange={(e) => run(update, { [o.field]: e.target.checked }, t("Настройки приватности сохранены"))}
          />
        ))}
      </div>
      <p className="mt-4 border-t border-line pt-4 text-sm text-muted">
        {consentAt
          ? t("Согласие на обработку и публикацию данных профиля дано {date}.", { date: formatDate(consentAt) })
          : t("Согласие на обработку и публикацию данных профиля не зафиксировано.")}{" "}
        {t("Снять профиль с публикации — «Скрыть профиль от работодателей» в форме профиля; отозвать согласие — удалить аккаунт.")}
      </p>
    </Card>
  );
}
