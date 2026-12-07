import { ArrowRight, Compass, X } from "lucide-react";
import { useId, useRef, useState } from "react";
import { Link } from "react-router";
import { Button, buttonClasses } from "../../ui/Button";
import "./firstSteps.css";

const guides = {
  candidate: [
    { title: "Заполните профиль", text: "Добавьте опыт и навыки вручную или загрузите резюме. Проверьте данные перед сохранением.", to: "/app", action: "Открыть профиль" },
    { title: "Подберите вакансию", text: "Укажите специализацию или формат работы. Откройте вакансию и прочитайте условия.", to: "/app/vacancies", action: "Посмотреть вакансии" },
    { title: "Отправьте отклик", text: "Откройте подходящую вакансию и откликнитесь. Можно приложить сопроводительное письмо.", to: "/app/vacancies", action: "Посмотреть вакансии" },
    { title: "Проверьте ответ", text: "Откройте «Мои отклики», чтобы увидеть статус и ответ компании.", to: "/app/responses", action: "Открыть мои отклики" },
  ],
  employer: [
    { title: "Создайте вакансию", text: "Укажите задачи, требования и условия. Черновик можно изменить перед публикацией.", to: "/company", action: "Открыть вакансии" },
    { title: "Опубликуйте вакансию", text: "Если компания прошла проверку, опубликуйте черновик и скопируйте ссылку на вакансию.", to: "/company", action: "Открыть вакансии" },
    { title: "Посмотрите отклики", text: "Выберите вакансию, чтобы увидеть отклики, и ответьте подходящим кандидатам.", to: "/company/applications", action: "Открыть отклики" },
    { title: "Предложите собеседование", text: "Откройте раздел собеседований и предложите кандидату несколько вариантов времени.", to: "/company/interviews", action: "Открыть собеседования" },
  ],
};

export function FirstSteps({ role }: { role: keyof typeof guides }) {
  const id = useId();
  const launcher = useRef<HTMLButtonElement>(null);
  const next = useRef<HTMLButtonElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const [expanded, setExpanded] = useState(false);
  const [step, setStep] = useState(0);
  const steps = guides[role];
  const current = steps[step];
  const last = step === steps.length - 1;

  function open() {
    setExpanded(true);
    heading.current?.focus();
  }

  function close(reset = false) {
    if (reset) setStep(0);
    setExpanded(false);
    launcher.current?.focus();
  }

  return (
    <section
      aria-labelledby={id + "-title"}
      className="first-steps no-print"
      onKeyDown={(event) => {
        if (expanded && event.key === "Escape" && !event.defaultPrevented) {
          event.stopPropagation();
          close();
        }
      }}
    >
      <div className="first-steps-header">
        <h2 id={id + "-title"} tabIndex={-1} ref={heading}>
          <Compass className="first-steps-mark" aria-hidden />
          Первые шаги
        </h2>
        <button
          type="button"
          ref={launcher}
          className={buttonClasses("ghost", "sm")}
          aria-expanded={expanded}
          aria-controls={id}
          onClick={expanded ? () => close() : open}
        >
          {expanded ? <><X size={16} aria-hidden /> Закрыть</> : step > 0 ? "Продолжить подсказки" : "Открыть подсказки"}
        </button>
      </div>
      <div id={id} hidden={!expanded}>
        {expanded && (
          <div className="first-steps-body">
            <div key={step} className="first-steps-detail">
              <span className="first-steps-count" aria-hidden>{step + 1} / {steps.length}</span>
              <h3>{current.title}</h3>
              <p>{current.text}</p>
            </div>
            <p className="sr-only" role="status">{`Подсказка ${step + 1} из ${steps.length}. ${current.title}. ${current.text}`}</p>
            <div className="first-steps-actions">
              <Link to={current.to} className={buttonClasses("primary", "sm")}>
                {current.action}<ArrowRight size={16} aria-hidden />
              </Link>
              {step > 0 && <Button variant="ghost" size="sm" onClick={() => {
                if (step === 1) next.current?.focus();
                setStep(step - 1);
              }}>Назад</Button>}
              <button type="button" ref={next} className={buttonClasses("secondary", "sm")} onClick={() => last ? close(true) : setStep(step + 1)}>
                {last ? "Закончить просмотр" : "Следующая подсказка"}
              </button>
              <Button variant="ghost" size="sm" onClick={() => close(true)}>Пропустить обучение</Button>
            </div>
          </div>
        )}
      </div>
    </section>
  );
}
