import { ArrowDown, ArrowUpRight, BriefcaseBusiness, CalendarDays, ClipboardCheck, FileText, Link2, Send } from "lucide-react";
import { Link } from "react-router";
import { useAuth } from "../../auth/AuthProvider";
import { portalPath } from "../../auth/portal";
import { pilotContact } from "../../lib/deployment";
import { buttonClasses } from "../../ui/Button";
import { Logo } from "../../ui/Logo";
import "./landing.css";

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
          <a className="landing-nav-link" href="#workflow">Как работает</a>
          <Link to={home ?? "/login"} className={buttonClasses("secondary", "sm")}>
            {home ? "В кабинет" : "Войти"}
          </Link>
        </nav>
      </header>

      <main className="landing-wrap">
        <section className="landing-hero" aria-labelledby="landing-title">
          <h1 id="landing-title">Найм джуна начинается с отклика</h1>
          <p>Соберите отклики на одну вакансию и узнайте, кто подтвердил грейд тестом.</p>
          <div className="landing-actions">
            <a href="#pilot" className={buttonClasses("primary", "lg")}>
              Обсудить пилот <ArrowDown className="size-4" aria-hidden />
            </a>
            <Link to={candidate} className={buttonClasses("secondary", "lg")}>Я ищу работу</Link>
          </div>
        </section>

        <section id="workflow" className="intake" aria-labelledby="workflow-title">
          <h2 id="workflow-title">Как проходит отбор</h2>
          <div className="intake-map">
            <div className="intake-endpoints">
              <Lane role="Компания" action="Публикует вакансию" icon={BriefcaseBusiness} />
              <Lane role="Кандидат" action="Открывает ссылку" icon={Link2} />
            </div>
            <span className="intake-join" aria-hidden />
            <div className="intake-core">
              <div className="intake-ticket">
                <Send size={21} aria-hidden />
                <h3>Отклик на вакансию</h3>
              </div>
              <p><ClipboardCheck size={16} aria-hidden /> Тест на грейд по желанию</p>
            </div>
            <span className="intake-join intake-join--out" aria-hidden />
            <div className="intake-endpoints">
              <Lane role="Компания" action="Выбирает, кого пригласить" icon={CalendarDays} />
              <Lane role="Кандидат" action="Следит за статусом" icon={FileText} />
            </div>
          </div>
          <p className="intake-note">Подтверждённый грейд и балл видны в отклике, если кандидат открыл профиль работодателям.</p>
        </section>

        <section id="pilot" className="landing-pilot" aria-labelledby="pilot-title">
          <div>
            <h2 id="pilot-title">Платный пилот на одну вакансию</h2>
            <p>Поможем настроить вакансию и провести первый отбор. Согласуем объём и стоимость до старта.</p>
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
        </section>
      </main>

      <footer className="landing-wrap landing-footer">
        <span>IT Match</span>
        <p>Контакты кандидата открываются после отклика или принятия приглашения.</p>
      </footer>
    </div>
  );
}

function Lane({ role, action, icon: Icon }: { role: "Компания" | "Кандидат"; action: string; icon: typeof Link2 }) {
  return (
    <div className={role === "Компания" ? "intake-lane" : "intake-lane intake-lane--candidate"}>
      <span className="intake-lane-icon"><Icon size={19} aria-hidden /></span>
      <div>
        <span className="intake-lane-role">{role}</span>
        <p>{action}</p>
      </div>
    </div>
  );
}
