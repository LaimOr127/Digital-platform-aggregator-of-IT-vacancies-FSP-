import { ArrowDown, ArrowUpRight, ClipboardCheck, Link2, UsersRound } from "lucide-react";
import { Link } from "react-router";
import { useAuth } from "../../auth/AuthProvider";
import { portalPath } from "../../auth/portal";
import { pilotContact } from "../../lib/deployment";
import { buttonClasses } from "../../ui/Button";
import { Logo } from "../../ui/Logo";

const steps = [
  { icon: Link2, title: "Разошлите одну ссылку", text: "Опубликуйте вакансию с требованиями и вилкой. Поделитесь ссылкой в тех каналах, где уже ищете кандидатов." },
  { icon: ClipboardCheck, title: "Соберите отклики и результаты", text: "Если кандидат подтвердит грейд тестом и откроет профиль работодателям, вы увидите грейд и балл в отклике." },
  { icon: UsersRound, title: "Пригласите на интервью", text: "Откройте отклики по нужной вакансии, оцените профиль и согласуйте встречу в кабинете." },
];

export function Landing() {
  const auth = useAuth();
  const home = auth.user ? portalPath(auth.user.role) : null;
  const company = auth.user?.role === "employer" ? "/company" : "/register?role=employer";
  const candidate = auth.user?.role === "candidate" ? "/app" : "/register?role=candidate";

  return (
    <div className="landing">
      <header className="landing-wrap landing-header">
        <Logo />
        <nav aria-label="Основная навигация">
          <a className="landing-nav-extra" href="#workflow">Как работает</a>
          <Link to={home ?? "/login"} className={buttonClasses("secondary", "sm")}>
            {home ? "В кабинет" : "Войти"}
          </Link>
        </nav>
      </header>

      <main id="content">
        <section className="landing-wrap landing-hero" aria-labelledby="hero">
          <div>
            <p className="landing-audience">Для IT-команд, которые нанимают стажёров и джунов</p>
            <h1 id="hero">Кого пригласить на интервью?</h1>
            <p className="landing-description">
              Соберите отклики на одну вакансию и посмотрите, кто уже подтвердил грейд тестом.
            </p>
            <div className="landing-actions">
              <a href="#pilot" className={buttonClasses("primary", "lg")}>
                Пилот для компании <ArrowDown className="size-4" aria-hidden />
              </a>
              <Link to={candidate} className="landing-text-link">Я ищу работу</Link>
            </div>
          </div>

          <figure className="landing-workflow" aria-labelledby="workflow-preview">
            <figcaption id="workflow-preview">Путь отклика</figcaption>
            <ol>
              {steps.map(({ icon: Icon, ...step }, i) => (
                <li key={step.title}>
                  <span className="landing-workflow-icon"><Icon size={22} aria-hidden /></span>
                  <div>
                    <span>{["Вакансия", "Тест на грейд", "Собеседование"][i]}</span>
                    <strong>{["Ссылка для кандидатов", "Результат в отклике", "Приглашение из кабинета"][i]}</strong>
                  </div>
                </li>
              ))}
            </ol>
          </figure>
        </section>

        <section className="landing-wrap landing-steps" aria-labelledby="workflow">
          <h2 id="workflow">От вакансии до интервью</h2>
          <ol>
            {steps.map(({ title, text }, i) => (
              <li key={title}>
                <span className="landing-step-number" aria-hidden>{i + 1}</span>
                <h3>{title}</h3>
                <p>{text}</p>
              </li>
            ))}
          </ol>
        </section>

        <section className="landing-wrap landing-pilot" aria-labelledby="pilot">
          <div className="landing-pilot-panel">
            <div>
              <h2 id="pilot">Платный пилот на одну вакансию</h2>
              <p>Поможем настроить вакансию и пройти первый отбор. Согласуем объём и стоимость до старта.</p>
            </div>
            {pilotContact ? (
              <a href={pilotContact} className={buttonClasses("primary", "lg")}>
                Написать о пилоте <ArrowUpRight className="size-4" aria-hidden />
              </a>
            ) : (
              <Link to={company} className={buttonClasses("primary", "lg")}>
                {auth.user?.role === "employer" ? "Открыть кабинет компании" : "Создать аккаунт компании"}
              </Link>
            )}
          </div>
        </section>
      </main>

      <footer className="landing-wrap landing-footer">
        <strong>IT Match</strong>
        <p>Контакты кандидата открываются после отклика или принятия приглашения.</p>
      </footer>
    </div>
  );
}
