import { useLocale } from "../../i18n/LocaleProvider";
import { Alert } from "../../ui/Alert";
import { Button } from "../../ui/Button";

export function OnboardingActionError({ onRetry }: { onRetry: () => void }) {
  const { messages: { common, onboarding } } = useLocale();
  return (
    <Alert>
      <div className="flex flex-wrap items-center gap-2">
        <span>{onboarding.saveFailed}</span>
        <Button variant="secondary" size="sm" onClick={onRetry}>{common.retries}</Button>
      </div>
    </Alert>
  );
}
