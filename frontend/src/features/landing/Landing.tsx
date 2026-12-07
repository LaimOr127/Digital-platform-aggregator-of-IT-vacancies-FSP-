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
import { LanguageSelect } from "../../i18n/LanguageSelect";
import { useLocale } from "../../i18n/LocaleProvider";
import { pilotContact } from "../../lib/deployment";
import { buttonClasses } from "../../ui/Button";
import { Logo } from "../../ui/Logo";
import { Shtrikh } from "../onboarding/Shtrikh";
import "./landing.css";

const journeyIcons = [BriefcaseBusiness, FileText, CalendarDays];

export function Landing() {
  const auth = useAuth();
  const { messages: { landing } } = useLocale();
  const [audience, setAudience] = useState<"candidate" | "employer">(
    "candidate",
  );
  const [step, setStep] = useState(0);
  const home = auth.user ? portalPath(auth.user.role) : null;
  const company =
    auth.user?.role === "employer" ? "/company" : "/register?role=employer";
  const candidate =
    auth.user?.role === "candidate" ? "/app" : "/register?role=candidate";
  const journey = landing[audience];
  const current = journey[step];
  const Icon = journeyIcons[step];

  return (
    <div className="landing">
      <header className="landing-wrap landing-header">
        <Logo />
        <nav aria-label={landing.nav}>
          <a className="landing-nav-link" href="#workflow">
            {landing.how}
          </a>
          <Link
            to={home ?? "/login"}
            className={buttonClasses("secondary", "sm")}
          >
            {home ? landing.dashboard : landing.signIn}
          </Link>
          <LanguageSelect compact />
        </nav>
      </header>
      <main>
        <section
          className="landing-wrap landing-hero"
          aria-labelledby="landing-title"
        >
          <div className="audience-switch" role="group" aria-label={landing.goal}>
            <span key={audience} className="audience-light" data-employer={audience === "employer"} aria-hidden />
            <button
              type="button"
              aria-pressed={audience === "candidate"}
              onClick={() => {
                setAudience("candidate");
                setStep(0);
              }}
            >
              {landing.job}
            </button>
            <button
              type="button"
              aria-pressed={audience === "employer"}
              onClick={() => {
                setAudience("employer");
                setStep(0);
              }}
            >
              {landing.hire}
            </button>
          </div>
          <h1 id="landing-title">
            {audience === "candidate" ? (
              <>
                {landing.candidateTitle}
                <br />
                {landing.candidateSub}
              </>
            ) : (
              <>
                {landing.employerTitle}
                <br />
                {landing.employerSub}
              </>
            )}
          </h1>
          <p>
            {audience === "candidate"
              ? landing.candidateText
              : landing.employerText}
          </p>
          <div className="landing-actions">
            {audience === "candidate" ? (
              <Link to={candidate} className={buttonClasses("primary", "lg")}>
                {landing.findJob} <ArrowRight size={18} aria-hidden />
              </Link>
            ) : (
              <a href="#pilot" className={buttonClasses("primary", "lg")}>
                {landing.oneJob} <ArrowRight size={18} aria-hidden />
              </a>
            )}
            <a href="#workflow" className="landing-text-link">
              <Shtrikh />
              {landing.seeHow}
            </a>
          </div>
        </section>
        <section
          id="workflow"
          className="landing-wrap journey"
          aria-labelledby="workflow-title"
        >
          <div className="journey-heading">
            <h2 id="workflow-title">{landing.workflow}</h2>
            <p>{landing.workflowText}</p>
          </div>
          <div className="journey-layout">
            <div
              className="journey-steps"
              role="group"
              aria-label={landing.steps}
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
                      {landing.short[index]}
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
          aria-label={landing.features}
        >
          <div>
            <ShieldCheck size={26} strokeWidth={1.5} aria-hidden />
            <h2>{landing.privacy}</h2>
            <p>
              {landing.privacyText}
            </p>
          </div>
          <div>
            <CheckCheck size={26} strokeWidth={1.5} aria-hidden />
            <h2>{landing.skills}</h2>
            <p>
              {landing.skillsText}
            </p>
          </div>
        </section>
        <section
          id="pilot"
          className="landing-wrap landing-pilot"
          aria-labelledby="pilot-title"
        >
          <div>
            <span className="pilot-audience">{landing.team}</span>
            <h2 id="pilot-title">
              {landing.pilotTitle}
              <br />{landing.pilotSub}
            </h2>
            <p>
              {landing.pilotText}
            </p>
          </div>
          {pilotContact ? (
            <a href={pilotContact} className={buttonClasses("primary", "lg")}>
              {landing.pilot} <ArrowUpRight size={18} aria-hidden />
            </a>
          ) : (
            <Link to={company} className={buttonClasses("primary", "lg")}>
              {auth.user?.role === "employer"
                ? landing.company
                : landing.register}
            </Link>
          )}
        </section>
      </main>
      <footer className="landing-wrap landing-footer">
        <Logo />
        <p>{landing.footer}</p>
        <Link to={home ?? "/login"}>
          {home ? landing.dashboard : landing.signInBrand}
        </Link>
      </footer>
    </div>
  );
}
