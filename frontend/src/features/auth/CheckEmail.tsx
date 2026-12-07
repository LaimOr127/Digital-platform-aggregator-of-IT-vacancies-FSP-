import { useScreenCopy } from "../../i18n/useScreenCopy";
import { MailCheck } from "lucide-react";
import { useEffect, useState } from "react";
import { authApi } from "../../api/endpoints";
import { errorMessage } from "../../api/errors";
import { Alert } from "../../ui/Alert";
import { Button } from "../../ui/Button";

const COOLDOWN_SECONDS = 60;

/** Повтор письма подтверждения с паузой: не даёт засыпать ящик письмами. */
function useResendVerification(email: string, vacancyId?: string) {
  const [left, setLeft] = useState(0);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (left <= 0) return;
    const timer = setTimeout(() => setLeft((s) => s - 1), 1000);
    return () => clearTimeout(timer);
  }, [left]);

  const resend = async () => {
    setPending(true);
    try {
      await authApi.resendVerification(email, vacancyId);
      // успех виден по кнопке (отсчёт до следующей отправки) — отдельная плашка не нужна
      setError(null);
      setLeft(COOLDOWN_SECONDS);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setPending(false);
    }
  };
  return { resend, pending, error, left };
}

type VerificationProps = { email: string; vacancyId?: string };

export function ResendButton({ email, vacancyId }: VerificationProps) {
  const t = useScreenCopy();
  const { resend, pending, error, left } = useResendVerification(email, vacancyId);
  return (
    <div className="flex flex-col gap-3">
      {error && <Alert tone="danger">{error}</Alert>}
      <Button variant="secondary" onClick={resend} loading={pending} disabled={left > 0}>
        {left > 0 ? t("Письмо отправлено · ещё раз через {time} с", { time: left }) : t("Отправить письмо ещё раз")}
      </Button>
    </div>
  );
}

/** Экран после регистрации: вход откроется, когда адрес будет подтверждён. */
export function CheckEmail({ email, vacancyId }: VerificationProps) {
  const t = useScreenCopy();
  return (
    <div className="flex flex-col gap-5">
      <div className="flex items-start gap-3 rounded-xl border border-accent/30 bg-accent/5 p-4 text-sm">
        <MailCheck className="mt-0.5 size-5 shrink-0 text-accent" aria-hidden />
        <div>
          <p className="font-medium">{t("Проверьте почту")}</p>
          <p className="mt-1 text-muted">
            {t("Мы отправили письмо на") + " "}<span className="break-all text-fg">{email}</span>{t(". Откройте ссылку в нём, чтобы подтвердить адрес и войти. Ссылка действует 24 часа.")}
          </p>
        </div>
      </div>
      <p className="text-xs text-muted">{t("Письма нет? Проверьте папку «Спам» или отправьте его ещё раз.")}</p>
      <ResendButton email={email} vacancyId={vacancyId} />
    </div>
  );
}
