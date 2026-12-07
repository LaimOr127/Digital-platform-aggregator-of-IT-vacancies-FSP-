// Итог теста: подтверждён ли грейд, оценка уровня на шкале грейдов, результаты по темам.
import { useScreenCopy } from "../../../i18n/useScreenCopy";
import { CheckCircle2, CircleAlert } from "lucide-react";
import type { AttemptResult, Grade } from "../../../api/types";
import { useFormats } from "../../../i18n/useFormats";
import { GRADES } from "../../../lib/fields";
import { Card, CardTitle } from "../../../ui/Card";

export function ResultCard({ result }: { result: AttemptResult }) {
  const t = useScreenCopy();
  const { labels } = useFormats();
  const passed = result.result === "passed";
  const Icon = passed ? CheckCircle2 : CircleAlert;
  return (
    <Card className={passed ? "border-accent/40" : "border-warn/40"}>
      <div className="flex items-start gap-3">
        <Icon className={`mt-0.5 size-6 shrink-0 ${passed ? "text-accent" : "text-warn"}`} aria-hidden />
        <div>
          <CardTitle>{t(passed ? "Грейд {level} подтверждён" : "Грейд {level} пока не подтверждён", { level: labels.grade[result.grade] })}</CardTitle>
          <p className="mt-1 text-sm text-muted">{verdict(result, t)}</p>
        </div>
      </div>
      <dl className="mt-5 grid grid-cols-2 gap-3 sm:grid-cols-3">
        <Stat label={t("Верных ответов")} value={t("{score} из {total}", { score: result.correct ?? 0, total: result.total })} />
        <Stat label={t("Оценка уровня")} value={result.theta !== null ? t("{score} из {total}", { score: result.theta.toFixed(1), total: 5 }) : "—"} />
        {passed && <Stat label={t("Место в категории")} value={t("{score} из {total}", { score: result.score ?? 0, total: 100 })} />}
      </dl>
      {result.theta !== null && <LevelScale theta={result.theta} target={result.grade} />}
      {result.focus_losses > 0 && (
        <p className="mt-4 text-sm text-muted">
          {t("Уходов со вкладки во время теста:") + " "}{result.focus_losses}{t(". Это сигнал для вас, на результат не влияет.")}
        </p>
      )}
      {result.topics.length > 0 && (
        <section className="mt-6">
          <h3 className="text-sm font-semibold">{t("Результаты по темам")}</h3>
          <ul className="mt-3 grid gap-2 sm:grid-cols-2">
            {result.topics.map((topic) => (
              <li key={topic.topic} className="flex items-center justify-between gap-3 rounded-lg bg-surface-2 px-3 py-2 text-sm">
                <span className="truncate">{topic.topic}</span>
                <span className="shrink-0 tabular text-muted">
                  {t("{score} из {total}", { score: topic.correct, total: topic.total })}
                </span>
              </li>
            ))}
          </ul>
        </section>
      )}
    </Card>
  );
}

function verdict(result: AttemptResult, t: ReturnType<typeof useScreenCopy>): string {
  if (result.violation === "screenshot") {
    return t("Тест не засчитан: во время теста нажата клавиша снимка экрана. Этот грейд и грейды выше — через 14 дней, грейд ниже — сразу.");
  }
  if (result.result === "failed") {
    return t("Грейд не понижается: можно сразу пройти тест на грейд ниже, а этот и грейды выше — через 14 дней.");
  }
  if (result.confident) return t("Уверенный результат: в течение 14 дней можно сразу подтвердить грейд выше.");
  return t("Вы в категории — работодатели видят её и результат теста. Сменить грейд можно через три месяца.");
}

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-xl bg-surface-2 p-3">
      <dt className="text-xs text-muted">{label}</dt>
      <dd className="mt-1 font-semibold tabular">{value}</dd>
    </div>
  );
}

/** Шкала грейдов 1–5 с отметкой оценки уровня и проходным порогом заявленного грейда. */
function LevelScale({ theta, target }: { theta: number; target: Grade }) {
  const t = useScreenCopy();
  const { labels } = useFormats();
  const position = (value: number) => `${Math.min(100, Math.max(0, ((value - 0.5) / 5) * 100))}%`;
  const threshold = GRADES.indexOf(target) + 1 - 0.5;
  return (
    <figure className="mt-6" aria-label={t("Оценка уровня {level}, порог грейда {threshold}", { level: theta.toFixed(1), threshold: threshold.toFixed(1) })}>
      <div className="relative h-8">
        <div className="absolute inset-x-0 top-1/2 h-1.5 -translate-y-1/2 rounded-full bg-surface-2" aria-hidden />
        <span
          aria-hidden
          className="absolute top-1/2 h-5 -translate-y-1/2 border-l-2 border-dashed border-muted"
          style={{ left: position(threshold) }}
        />
        <span
          aria-hidden
          className="absolute top-1/2 size-4 -translate-x-1/2 -translate-y-1/2 rounded-full bg-accent ring-4 ring-surface"
          style={{ left: position(theta) }}
        />
      </div>
      <div className="relative h-4 text-[11px] text-muted" aria-hidden>
        {GRADES.map((g, i) => (
          <span key={g} className="absolute -translate-x-1/2" style={{ left: position(i + 1) }}>
            {labels.grade[g]}
          </span>
        ))}
      </div>
      <figcaption className="mt-2 text-xs text-muted">{t("Пунктир — порог заявленного грейда, точка — ваша оценка уровня.")}</figcaption>
    </figure>
  );
}
