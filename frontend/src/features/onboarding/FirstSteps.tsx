import { ArrowRight, Compass, X } from "lucide-react";
import { useId, useRef, useState } from "react";
import { Link } from "react-router";
import { interpolate, useLocale } from "../../i18n/LocaleProvider";
import { Button, buttonClasses } from "../../ui/Button";
import "./firstSteps.css";

const guideRoutes = {
  candidate: ["/app", "/app/vacancies", "/app/vacancies", "/app/responses"],
  employer: ["/company", "/company", "/company/applications", "/company/interviews"],
};

type GuideRole = keyof typeof guideRoutes;

export function FirstSteps({ role }: { role: GuideRole }) {
  const { messages: { common, onboarding } } = useLocale();
  const id = useId();
  const launcher = useRef<HTMLButtonElement>(null);
  const next = useRef<HTMLButtonElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const [expanded, setExpanded] = useState(false);
  const [step, setStep] = useState(0);
  const steps = onboarding[role];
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
          {onboarding.title}
        </h2>
        <button
          type="button"
          ref={launcher}
          className={buttonClasses("ghost", "sm")}
          aria-expanded={expanded}
          aria-controls={id}
          onClick={expanded ? () => close() : open}
        >
          {expanded ? <><X size={16} aria-hidden /> {common.close}</> : step > 0 ? onboarding.resume : onboarding.open}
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
            <p className="sr-only" role="status">{interpolate(onboarding.status, { step: step + 1, total: steps.length, title: current.title, text: current.text })}</p>
            <div className="first-steps-actions">
              <Link to={guideRoutes[role][step]} className={buttonClasses("primary", "sm")}>
                {current.action}<ArrowRight size={16} aria-hidden />
              </Link>
              {step > 0 && <Button variant="ghost" size="sm" onClick={() => {
                if (step === 1) next.current?.focus();
                setStep(step - 1);
              }}>{common.back}</Button>}
              <button type="button" ref={next} className={buttonClasses("secondary", "sm")} onClick={() => last ? close(true) : setStep(step + 1)}>
                {last ? onboarding.done : onboarding.next}
              </button>
              <Button variant="ghost" size="sm" onClick={() => close(true)}>{onboarding.skip}</Button>
            </div>
          </div>
        )}
      </div>
    </section>
  );
}
