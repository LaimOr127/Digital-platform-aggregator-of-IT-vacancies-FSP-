import { useScreenCopy } from "../../i18n/useScreenCopy";
import { useMutation } from "@tanstack/react-query";
import { MailCheck } from "lucide-react";
import { useEffect, useState } from "react";
import { authApi } from "../../api/endpoints";
import { errorMessage } from "../../api/errors";
import { forgetLinkToken, readLinkToken } from "../../lib/linkToken";
import { requestedVacancy, vacancyPath, withNext } from "../../lib/vacancyLink";
import { Button } from "../../ui/Button";
import { AuthLayout } from "./AuthLayout";
import { StatusPanel } from "./StatusPanel";

const RETRY = "Войдите с email и паролем — на экране входа можно отправить новое письмо.";

/** Подтверждение почты по ссылке из письма. Только по нажатию кнопки: почтовые сканеры,
 * открывающие ссылки сами, не подтвердят чужой аккаунт. */
export default function VerifyEmailPage() {
  const t = useScreenCopy();
  const [token] = useState(() => readLinkToken());
  const [vacancy] = useState(() => {
    const id = new URLSearchParams(window.location.hash.slice(1)).get("vacancy");
    return id ? requestedVacancy(vacancyPath(id)) : null;
  });
  useEffect(forgetLinkToken, []);
  const verify = useMutation({ mutationFn: authApi.verifyEmail });

  return (
    <AuthLayout title={t("Подтверждение почты")}>
      {!token && (
        <StatusPanel ok={false} title={t("Ссылка неполная")} action={{ to: "/login", label: t("Ко входу") }}>
          {t("Откройте ссылку из письма целиком.") + " "}{t(RETRY)}
        </StatusPanel>
      )}
      {token && verify.isSuccess && (
        <StatusPanel ok title={t("Почта подтверждена")} action={{ to: withNext("/login", vacancy), label: t("Войти") }}>
          {t("Теперь можно войти в аккаунт с вашим email и паролем.")}
        </StatusPanel>
      )}
      {token && verify.isError && (
        <StatusPanel ok={false} title={t("Не удалось подтвердить")} action={{ to: withNext("/login", vacancy), label: t("Ко входу") }}>
          {errorMessage(verify.error)}. {t(RETRY)}
        </StatusPanel>
      )}
      {token && verify.isIdle && (
        <div className="flex flex-col gap-5">
          <div className="flex items-start gap-3 text-sm text-muted">
            <MailCheck className="mt-0.5 size-5 shrink-0 text-accent" aria-hidden />
            {t("Осталось подтвердить, что это ваш адрес.")}
          </div>
          <Button size="lg" onClick={() => verify.mutate(token)}>
            {t("Подтвердить почту")}
          </Button>
        </div>
      )}
      {token && verify.isPending && (
        <Button size="lg" loading>
          {t("Подтверждаем…")}
        </Button>
      )}
    </AuthLayout>
  );
}
