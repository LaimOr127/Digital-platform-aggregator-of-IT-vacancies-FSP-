// Прохождение теста: все задания на одной странице, таймер, отправка до истечения времени.
// Правильные ответы в браузер не приходят: проверка — только на сервере.
import { useScreenCopy } from "../../../i18n/useScreenCopy";
import { Clock, Send } from "lucide-react";
import { useCallback, useEffect, useId, useRef, useState } from "react";
import type { Attempt, AttemptResult, Question } from "../../../api/types";
import { errorMessage } from "../../../api/errors";
import { useContentGuard, useFocusGuard } from "../../../lib/contentGuard";
import { useFormats } from "../../../i18n/useFormats";
import { Badge } from "../../../ui/Badge";
import { Button } from "../../../ui/Button";
import { Card } from "../../../ui/Card";
import { ConfirmDialog } from "../../../ui/ConfirmDialog";
import { Input } from "../../../ui/form";
import { useToast } from "../../../ui/Toast";
import { Watermark } from "../../../ui/Watermark";
import { useProfile } from "../hooks";
import { useReportViolation, useSubmitAttempt } from "./hooks";

type Props = { attempt: Attempt; onFinished: (result: AttemptResult) => void };

export function TestRunner({ attempt, onFinished }: Props) {
  const t = useScreenCopy();
  const { labels } = useFormats();
  const [answers, setAnswers] = useState<(string | null)[]>(() => attempt.questions.map(() => null));
  const [confirming, setConfirming] = useState(false);
  const submit = useSubmitAttempt();
  const violation = useReportViolation();
  const notify = useToast();
  const focus = useFocusGuard();
  const anonId = useProfile().data?.anon_id;
  // PrintScreen — тест не засчитан (сервер завершает попытку как проваленную)
  const guard = useContentGuard<HTMLDivElement>(() => {
    violation.mutate(attempt.id, {
      onSuccess: onFinished,
      onError: (err) => notify(errorMessage(err), "error"),
    });
  });
  const answered = answers.filter((a) => a !== null && a !== "").length;
  const total = attempt.questions.length;

  const send = useCallback(async () => {
    setConfirming(false);
    try {
      onFinished(
        await submit.mutateAsync({
          id: attempt.id,
          responses: answers.map((a) => (a === "" ? null : a)),
          focusLosses: focus.leaves,
        }),
      );
    } catch (err) {
      notify(errorMessage(err), "error");
    }
  }, [answers, attempt.id, focus.leaves, notify, onFinished, submit]);

  const seconds = useCountdown(attempt.deadline_at);
  // время вышло — отправляем то, что успели ответить (сервер примет в течение минуты)
  const sentOnTimeout = useRef(false);
  useEffect(() => {
    if (seconds === 0 && !sentOnTimeout.current && !submit.isPending) {
      sentOnTimeout.current = true;
      void send();
    }
  }, [seconds, send, submit.isPending]);

  const setAnswer = (index: number, value: string) =>
    setAnswers((prev) => prev.map((a, i) => (i === index ? value : a)));

  return (
    <div ref={guard} className="no-print flex select-none flex-col gap-5">
      <p className="rounded-xl border border-warn/40 bg-warn/10 px-4 py-3 text-sm">
        {t("Копирование заданий отключено, на заданиях — ваш идентификатор. Задания скрываются, пока окно неактивно; число уходов со вкладки видно в результате. PrintScreen — тест не засчитывается.")}
      </p>
      <div className="sticky top-28 z-20 flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-line bg-surface/95 px-5 py-3 backdrop-blur">
        <div>
          <p className="font-semibold">
            {t("Тест:") + " "}{labels.specialization[attempt.specialization]} · {labels.grade[attempt.grade]}
          </p>
          <p className="text-sm text-muted tabular">
            {t("Отвечено") + " "}{answered}{" " + t("из") + " "}{total}
          </p>
        </div>
        <Badge tone={seconds < 120 ? "warn" : "neutral"}>
          <Clock className="size-3.5" aria-hidden />
          <span className="tabular" aria-live={seconds < 60 ? "polite" : "off"}>
            {formatClock(seconds)}
          </span>
        </Badge>
      </div>
      <div className="relative">
        {anonId && <Watermark text={`IT Match · #${anonId.slice(0, 8).toUpperCase()}`} />}
        {focus.hidden && (
          <div className="absolute inset-0 z-20 flex items-start justify-center rounded-2xl bg-bg/95 p-10 text-center">
            <p className="max-w-md text-sm">
              {t("Задания скрыты, пока окно теста неактивно. Вернитесь на вкладку — время теста идёт.")}
            </p>
          </div>
        )}
        <ol className={`flex flex-col gap-4 ${focus.hidden ? "invisible" : ""}`}>
          {attempt.questions.map((q) => (
            <li key={q.index}>
              <QuestionCard question={q} value={answers[q.index]} onChange={(v) => setAnswer(q.index, v)} />
            </li>
          ))}
        </ol>
      </div>
      <div className="flex justify-end">
        <Button size="lg" loading={submit.isPending} onClick={() => (answered < total ? setConfirming(true) : void send())}>
          <Send className="size-4" aria-hidden />
          {t("Завершить тест")}
        </Button>
      </div>
      <ConfirmDialog
        open={confirming}
        title={t("Завершить тест?")}
        confirmLabel={t("Завершить")}
        tone="primary"
        pending={submit.isPending}
        onConfirm={() => void send()}
        onClose={() => setConfirming(false)}
      >
        {t("Без ответа осталось заданий:") + " "}{total - answered}{t(". Они будут засчитаны как неверные.")}
      </ConfirmDialog>
    </div>
  );
}

function QuestionCard({ question: q, value, onChange }: { question: Question; value: string | null; onChange: (v: string) => void }) {
  const t = useScreenCopy();
  const titleId = useId();
  return (
    <Card>
      <fieldset aria-labelledby={titleId}>
        <p className="text-xs text-muted">
          {t("Задание") + " "}{q.index + 1} · {q.topic}
        </p>
        <legend className="sr-only">{t("Задание") + " "}{q.index + 1}</legend>
        <p id={titleId} className="mt-1 font-medium leading-relaxed">
          {q.prompt}
        </p>
        {q.code && (
          <pre className="mt-3 overflow-x-auto rounded-xl border border-line bg-surface-2 p-4 text-sm leading-relaxed">
            <code>{q.code}</code>
          </pre>
        )}
        {q.kind === "choice" ? (
          <div className="mt-4 flex flex-col gap-2">
            {q.options.map((option, i) => (
              <label
                key={i}
                className="flex cursor-pointer items-start gap-3 rounded-xl border border-line px-4 py-3 text-sm transition-colors hover:border-muted/60 has-[:checked]:border-accent has-[:checked]:bg-accent/10"
              >
                <input
                  type="radio"
                  name={`q-${q.index}`}
                  value={i}
                  checked={value === String(i)}
                  onChange={() => onChange(String(i))}
                  className="mt-0.5 accent-[var(--accent)]"
                />
                <span className="leading-relaxed">{option}</span>
              </label>
            ))}
          </div>
        ) : (
          <Input
            aria-label={`Ответ на задание ${q.index + 1}`}
            inputMode="numeric"
            placeholder={t("Число")}
            className="mt-4 max-w-48 tabular"
            value={value ?? ""}
            onChange={(e) => onChange(e.target.value.slice(0, 32))}
          />
        )}
      </fieldset>
    </Card>
  );
}

/** Секунды до дедлайна по часам браузера; 0 — время вышло. */
function useCountdown(deadline: string): number {
  const [seconds, setSeconds] = useState(() => secondsUntil(deadline));
  useEffect(() => {
    setSeconds(secondsUntil(deadline));
    const timer = setInterval(() => setSeconds(secondsUntil(deadline)), 1000);
    return () => clearInterval(timer);
  }, [deadline]);
  return seconds;
}

function secondsUntil(deadline: string): number {
  return Math.max(0, Math.floor((new Date(deadline).getTime() - Date.now()) / 1000));
}

function formatClock(seconds: number): string {
  const m = Math.floor(seconds / 60);
  const s = seconds % 60;
  return `${m}:${String(s).padStart(2, "0")}`;
}
