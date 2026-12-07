// Как система формирует задания под вакансию: пример теста по её специализации, грейду и стеку.
// Каждый показ — новый вариант (параметры заданий меняются); правильные ответы, как и в самом
// тесте, остаются на сервере и сюда не приходят.
import { useScreenCopy } from "../../i18n/useScreenCopy";
import { useQuery } from "@tanstack/react-query";
import { RefreshCw } from "lucide-react";
import { employerApi } from "../../api/endpoints";
import { errorMessage } from "../../api/errors";
import type { Vacancy } from "../../api/types";
import { Alert } from "../../ui/Alert";
import { Button } from "../../ui/Button";
import { Dialog } from "../../ui/Dialog";
import { LoadingBlock } from "../../ui/Spinner";

export function TestPreviewDialog({ vacancy, onClose }: { vacancy: Vacancy | null; onClose: () => void }) {
  const t = useScreenCopy();
  const preview = useQuery({
    queryKey: ["assessment-preview", vacancy?.id],
    queryFn: () => employerApi.assessmentPreview(vacancy!.id),
    enabled: vacancy !== null,
    staleTime: Infinity,
  });
  return (
    <Dialog open={vacancy !== null} title={t("Пример теста для кандидатов")} onClose={onClose} wide>
      <p className="text-sm text-muted">
        {t("Тест собран под эту вакансию: специализация, навыки и уровень сложности. У каждого кандидата свой вариант заданий, поэтому чужие ответы не помогут.")}
      </p>
      {preview.error && <Alert>{errorMessage(preview.error)}</Alert>}
      {preview.isPending && <LoadingBlock />}
      {preview.data && (
        <>
          <ol className="mt-5 flex flex-col gap-4">
            {preview.data.map((q) => (
              <li key={q.index} className="rounded-xl border border-line p-4 text-sm">
                <p className="text-xs text-muted">
                  {q.index + 1}. {q.topic}{" " + t("· уровень") + " "}{q.level}
                  {q.skills.length > 0 && ` · ${q.skills.join(", ")}`}
                </p>
                <p className="mt-1 font-medium">{q.prompt}</p>
                {q.code && (
                  <pre className="mt-2 overflow-x-auto rounded-lg bg-surface-2 p-3 text-xs">
                    <code>{q.code}</code>
                  </pre>
                )}
                {q.options.length > 0 && (
                  <ul className="mt-2 flex list-disc flex-col gap-1 pl-5 text-muted">
                    {q.options.map((o) => (
                      <li key={o}>{o}</li>
                    ))}
                  </ul>
                )}
                {q.kind === "number" && <p className="mt-2 text-muted">{t("Ответ — число")}</p>}
              </li>
            ))}
          </ol>
          <div className="mt-5 flex justify-end">
            <Button variant="secondary" onClick={() => void preview.refetch()} loading={preview.isFetching}>
              <RefreshCw className="size-3.5" aria-hidden />
              {t("Другой вариант")}
            </Button>
          </div>
        </>
      )}
    </Dialog>
  );
}
