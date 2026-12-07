import {
  ArrowRight,
  ArrowUpRight,
  BriefcaseBusiness,
  CalendarDays,
  Check,
  CheckCheck,
  FileText,
  ShieldCheck,
} from "lucide-react";
import { useState } from "react";
import { Link } from "react-router";
import { useAuth } from "../../auth/AuthProvider";
import { portalPath } from "../../auth/portal";
import { pilotContact } from "../../lib/deployment";
import { buttonClasses } from "../../ui/Button";
import { Logo } from "../../ui/Logo";
import "./landing.css";

const journeys = {
  candidate: [
    {
      title: "Найдите свою вакансию",
      text: "Выбирайте по специализации, уровню и зарплате. Все условия — до отклика.",
      icon: BriefcaseBusiness,
      detail: "Сначала то, что важно вам",
      points: [
        "Специализация и задачи",
        "Уровень и зарплатная вилка",
        "Описание команды и работы",
      ],
    },
    {
      title: "Расскажите о себе",
      text: "Отправьте отклик. По желанию пройдите тест, чтобы подтвердить свой уровень.",
      icon: FileText,
      detail: "Ваш опыт заслуживает внимания",
      points: [
        "Профиль и сопроводительное письмо",
        "Тест на грейд по желанию",
        "Передача контактов с вашего согласия",
      ],
    },
    {
      title: "Познакомьтесь с командой",
      text: "Следите за ответом в кабинете и выберите удобное время из предложенных компанией.",
      icon: CalendarDays,
      detail: "Следующий шаг — знакомство",
      points: [
        "Статус отклика в кабинете",
        "Контакт работодателя после ответа",
        "Выбор времени собеседования",
      ],
    },
  ],
  employer: [
    {
      title: "Расскажите о вакансии",
      text: "Добавьте задачи, уровень и зарплату. Поделитесь ссылкой с кандидатами.",
      icon: BriefcaseBusiness,
      detail: "Начните с одной вакансии",
      points: [
        "Понятные задачи и условия",
        "Зарплатная вилка",
        "Прямая ссылка для кандидатов",
      ],
    },
    {
      title: "Познакомьтесь с кандидатами",
      text: "Смотрите отклики по нужной вакансии. Результат теста виден при открытом профиле кандидата.",
      icon: FileText,
      detail: "Всё для первого решения",
      points: [
        "Профиль и письмо кандидата",
        "Подтверждённый грейд при наличии",
        "Отклики по выбранной вакансии",
      ],
    },
    {
      title: "Пригласите на разговор",
      text: "Ответьте на отклик, оставьте контакт и предложите время собеседования.",
      icon: CalendarDays,
      detail: "От отклика к встрече",
      points: [
        "Ответ и контакт компании",
        "Несколько вариантов времени",
        "Выбор кандидата в вашем кабинете",
      ],
    },
  ],
};

export function Landing() {
  const auth = useAuth();
  const [audience, setAudience] = useState<"candidate" | "employer">(
    "candidate",
  );
  const [step, setStep] = useState(0);
  const home = auth.user ? portalPath(auth.user.role) : null;
  const company =
    auth.user?.role === "employer" ? "/company" : "/register?role=employer";
  const candidate =
    auth.user?.role === "candidate" ? "/app" : "/register?role=candidate";
  const journey = journeys[audience];
  const current = journey[step];
  const Icon = current.icon;

  return (
    <div className="landing">
      <header className="landing-wrap landing-header">
        <Logo />
        <nav aria-label="Основная навигация">
          <a className="landing-nav-link" href="#workflow">
            Как это работает
          </a>
          <Link
            to={home ?? "/login"}
            className={buttonClasses("secondary", "sm")}
          >
            {home ? "В кабинет" : "Войти"}
          </Link>
        </nav>
      </header>
      <main>
        <section
          className="landing-wrap landing-hero"
          aria-labelledby="landing-title"
        >
          <div className="audience-switch" role="group" aria-label="Я хочу">
            <span key={audience} className="audience-light" data-employer={audience === "employer"} aria-hidden />
            <button
              type="button"
              aria-pressed={audience === "candidate"}
              onClick={() => {
                setAudience("candidate");
                setStep(0);
              }}
            >
              Найти работу
            </button>
            <button
              type="button"
              aria-pressed={audience === "employer"}
              onClick={() => {
                setAudience("employer");
                setStep(0);
              }}
            >
              Найти сотрудника
            </button>
          </div>
          <h1 id="landing-title">
            {audience === "candidate" ? (
              <>
                Хорошая работа.
                <br />
                Начните знакомство.
              </>
            ) : (
              <>
                Ваша команда.
                <br />
                Следующее знакомство.
              </>
            )}
          </h1>
          <p>
            {audience === "candidate"
              ? "Вакансии в IT, понятные условия и возможность показать, что вы умеете. Сделайте первый шаг к своей команде."
              : "Соберите отклики, узнайте больше о навыках кандидатов и пригласите подходящих на разговор."}
          </p>
          <div className="landing-actions">
            {audience === "candidate" ? (
              <Link to={candidate} className={buttonClasses("primary", "lg")}>
                Найти свою вакансию <ArrowRight size={18} aria-hidden />
              </Link>
            ) : (
              <a href="#pilot" className={buttonClasses("primary", "lg")}>
                Начать с одной вакансии <ArrowRight size={18} aria-hidden />
              </a>
            )}
            <a href="#workflow" className="landing-text-link">
              Посмотреть, как всё устроено
            </a>
          </div>
        </section>
        <section
          id="workflow"
          className="landing-wrap journey"
          aria-labelledby="workflow-title"
        >
          <div className="journey-heading">
            <h2 id="workflow-title">Каждый шаг понятен.</h2>
            <p>От первого интереса до первой встречи.</p>
          </div>
          <div className="journey-layout">
            <div
              className="journey-steps"
              role="group"
              aria-label="Этапы знакомства"
            >
              {journey.map((item, index) => (
                <button
                  type="button"
                  key={item.title}
                  className="journey-step"
                  aria-pressed={step === index}
                  aria-controls="journey-detail"
                  onClick={() => setStep(index)}
                >
                  <span className="journey-step-number" aria-hidden>
                    {index + 1}
                  </span>
                  <span>
                    <strong className="journey-step-title">{item.title}</strong>
                    <strong className="journey-step-short">
                      {["Вакансия", "Отклик", "Встреча"][index]}
                    </strong>
                    <span>{item.text}</span>
                  </span>
                </button>
              ))}
            </div>
            <div
              className="journey-stage"
              id="journey-detail"
              aria-live="polite"
              aria-atomic="true"
            >
              <div className="journey-detail" key={audience + step}>
                <span className="journey-light" aria-hidden />
                <div className="journey-emblem">
                  <Icon size={36} strokeWidth={1.4} aria-hidden />
                </div>
                <h3>{current.detail}</h3>
                <ul>
                  {current.points.map((point) => (
                    <li key={point}>
                      <Check size={17} aria-hidden />
                      {point}
                    </li>
                  ))}
                </ul>
                <div className="journey-progress" aria-hidden>
                  {journey.map((item, index) => (
                    <span key={item.title} data-current={index === step} />
                  ))}
                </div>
              </div>
            </div>
          </div>
        </section>
        <section
          className="landing-wrap landing-reassurance"
          aria-label="Возможности сервиса"
        >
          <div>
            <ShieldCheck size={26} strokeWidth={1.5} aria-hidden />
            <h2>Вы решаете, чем делиться.</h2>
            <p>
              Контакты открываются после отклика или принятия приглашения.
              Видимость профиля можно настроить.
            </p>
          </div>
          <div>
            <CheckCheck size={26} strokeWidth={1.5} aria-hidden />
            <h2>Навыки говорят за вас.</h2>
            <p>
              Пройдите тест по специализации. Подтверждённый грейд дополнит ваш
              отклик, когда профиль открыт работодателям.
            </p>
          </div>
        </section>
        <section
          id="pilot"
          className="landing-wrap landing-pilot"
          aria-labelledby="pilot-title"
        >
          <div>
            <span className="pilot-audience">Для вашей команды</span>
            <h2 id="pilot-title">
              Первый найм.
              <br />С нашей поддержкой.
            </h2>
            <p>
              Платный пилот на одну вакансию. Поможем настроить её и провести
              первый отбор. Объём и стоимость согласуем до старта.
            </p>
          </div>
          {pilotContact ? (
            <a href={pilotContact} className={buttonClasses("primary", "lg")}>
              Обсудить пилот <ArrowUpRight size={18} aria-hidden />
            </a>
          ) : (
            <Link to={company} className={buttonClasses("primary", "lg")}>
              {auth.user?.role === "employer"
                ? "Открыть кабинет компании"
                : "Создать аккаунт компании"}
            </Link>
          )}
        </section>
      </main>
      <footer className="landing-wrap landing-footer">
        <Logo />
        <p>Работа начинается со знакомства.</p>
        <Link to={home ?? "/login"}>
          {home ? "В кабинет" : "Войти в IT Match"}
        </Link>
      </footer>
    </div>
  );
}
