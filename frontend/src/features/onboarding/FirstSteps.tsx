import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowRight, X } from "lucide-react";
import { useId, useRef, useState } from "react";
import { Link } from "react-router";
import { accountApi } from "../../api/endpoints";
import type { OnboardingPatch, OnboardingProgress, OnboardingStep } from "../../api/types";
import { interpolate, useLocale } from "../../i18n/LocaleProvider";
import { Alert } from "../../ui/Alert";
import { Button, buttonClasses } from "../../ui/Button";
import { LoadingBlock } from "../../ui/Spinner";
import { Shtrikh } from "./Shtrikh";
import { onboardingQueryKey } from "./useOnboardingAction";
import "./firstSteps.css";

type GuideRole = OnboardingProgress["role"];
type StepId = OnboardingStep["id"];
type GuideCopy = { title: string; text: string; action: string };

const guideRoutes: Record<GuideRole, Partial<Record<StepId, string>>> = {
  candidate: {
    profile_filled: "/app",
    vacancies_opened: "/app/vacancies",
    application_sent: "/app/vacancies",
    application_answered: "/app/responses",
    application_answer_opened: "/app/responses",
  },
  employer: {
    vacancy_created: "/company",
    vacancy_published: "/company",
    vacancy_link_copied: "/company",
    application_received: "/company/applications",
    applications_opened: "/company/applications",
    application_answered: "/company/applications",
    interview_proposed: "/company/interviews",
  },
};

export function FirstSteps({ role, userId }: { role: GuideRole; userId: string }) {
  const { messages: { common, onboarding } } = useLocale();
  const id = useId();
  const panel = useRef<HTMLElement>(null);
  const launcher = useRef<HTMLButtonElement>(null);
  const next = useRef<HTMLButtonElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const [expanded, setExpanded] = useState(false);
  const [viewedStep, setViewedStep] = useState<StepId>();
  const client = useQueryClient();
  const queryKey = onboardingQueryKey(userId, role);
  const change = useMutation({
    scope: { id: queryKey.join(":") },
    mutationFn: (action: OnboardingPatch["action"]) => accountApi.updateOnboarding({ action }),
    onMutate: () => client.cancelQueries({ queryKey }),
    onSuccess: (value, action) => {
      client.setQueryData(queryKey, value);
      if (action === "skip") close(true);
    },
  });
  const progress = useQuery({
    queryKey,
    queryFn: accountApi.onboarding,
    refetchInterval: (query) => expanded && !change.isPending && query.state.status === "success" ? 6000 : false,
    retry: false,
  });
  const copy: Partial<Record<StepId, GuideCopy>> = onboarding[role];
  const steps = (progress.data?.steps ?? []).flatMap((fact) => {
    const text = copy[fact.id];
    const to = guideRoutes[role][fact.id];
    return text && to ? [{ ...fact, ...text, to }] : [];
  });
  const index = steps.findIndex((item) => item.id === viewedStep);
  const firstIncomplete = steps.findIndex((item) => !item.completed);
  const step = index < 0 ? Math.max(0, firstIncomplete) : index;
  const current = steps[step];
  const total = progress.data?.steps.length ?? 0;
  const done = progress.data?.steps.filter((item) => item.completed).length ?? 0;
  const skipped = progress.data?.status === "skipped";
  const complete = progress.data?.status === "completed";
  const last = step === steps.length - 1;

  function open() {
    setExpanded(true);
    heading.current?.focus();
    if (skipped && !change.isPending) change.mutate("resume");
    else if (progress.data) void progress.refetch();
  }

  function close(reset = false) {
    if (reset) setViewedStep(undefined);
    setExpanded(false);
    if (panel.current?.contains(document.activeElement) || (reset && document.activeElement === document.body)) {
      launcher.current?.focus();
    }
  }

  return (
    <section
      ref={panel}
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
          <Shtrikh />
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
          {expanded ? <><X size={16} aria-hidden /> {common.close}</> : skipped || viewedStep ? onboarding.resume : onboarding.open}
        </button>
      </div>
      <div id={id} hidden={!expanded} aria-busy={progress.isPending || change.isPending}>
        {expanded && (
          <div className="first-steps-body">
            {(progress.isPending || (change.isPending && skipped)) && <LoadingBlock />}
            {(progress.isError || change.isError) && (
              <Alert>
                <div className="flex flex-wrap items-center gap-2">
                  <span>{change.isError ? onboarding.saveFailed : onboarding.loadFailed}</span>
                  <Button
                    variant="secondary"
                    size="sm"
                    loading={change.isPending || progress.isFetching}
                    onClick={() => change.isError ? change.mutate(change.variables) : void progress.refetch()}
                  >
                    {common.retries}
                  </Button>
                </div>
              </Alert>
            )}
            {current && !skipped && (
              <>
                <p className="text-sm text-muted">{complete ? onboarding.complete : interpolate(onboarding.active, { done, total })}</p>
                <div key={current.id} className="first-steps-detail">
                  <span className="first-steps-count" aria-hidden>{step + 1} / {steps.length}</span>
                  <h3>{current.title}</h3>
                  <p>{current.text}</p>
                  {current.completed && <p className="mt-1 text-sm">{onboarding.confirmed}</p>}
                </div>
                <p className="sr-only" role="status">{interpolate(onboarding.status, { step: step + 1, total: steps.length, title: current.title, text: current.text })}</p>
                <div className="first-steps-actions">
                  <Link to={current.to} className={buttonClasses("primary", "sm")}>
                    {current.action}<ArrowRight size={16} aria-hidden />
                  </Link>
                  {step > 0 && <Button variant="ghost" size="sm" onClick={() => {
                    if (step === 1) next.current?.focus();
                    setViewedStep(steps[step - 1].id);
                  }}>{common.back}</Button>}
                  <button type="button" ref={next} className={buttonClasses("secondary", "sm")} onClick={() => last ? close(true) : setViewedStep(steps[step + 1].id)}>
                    {last ? onboarding.done : onboarding.next}
                  </button>
                  {!complete && <Button variant="ghost" size="sm" loading={change.isPending} onClick={() => change.mutate("skip")}>{onboarding.skip}</Button>}
                </div>
              </>
            )}
          </div>
        )}
      </div>
    </section>
  );
}
