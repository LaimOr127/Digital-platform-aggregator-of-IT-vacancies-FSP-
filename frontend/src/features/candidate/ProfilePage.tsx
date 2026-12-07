import { useScreenCopy } from "../../i18n/useScreenCopy";
import { BadgeCheck, CircleCheck, CircleDashed, FileText, Link2 } from "lucide-react";
import { motion } from "motion/react";
import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router";
import { useSkills } from "../../api/queries";
import type { Profile } from "../../api/types";
import { errorMessage } from "../../api/errors";
import { fspEnabled } from "../../lib/deployment";
import { useFormats } from "../../i18n/useFormats";
import { searchTone } from "../../lib/tones";
import { requestedVacancy, withNext } from "../../lib/vacancyLink";
import { Alert } from "../../ui/Alert";
import { PageHeader } from "../../ui/AppShell";
import { Badge } from "../../ui/Badge";
import { buttonClasses } from "../../ui/Button";
import { Card, CardTitle } from "../../ui/Card";
import { LoadingBlock } from "../../ui/Spinner";
import { CHECKS, completeness } from "./completeness";
import { DeleteAccountCard } from "./DeleteAccountCard";
import { PrivacyCard } from "./PrivacyCard";
import { useProfile } from "./hooks";
import { ProfileForm } from "./ProfileForm";
import { newImportPath } from "./import/batch";
import type { AppliedProfile } from "./import/ImportWorkspace";

export function ProfilePage({ active = true, applied }: { active?: boolean; applied?: AppliedProfile } = {}) {
  const t = useScreenCopy();
  const profile = useProfile();
  const skills = useSkills();
  const error = profile.error ?? skills.error;
  // переход со страницы ФСП «заполнить профиль из анкеты»: флаг читается один раз и убирается
  // из адреса, чтобы обновление страницы не открывало импорт снова
  const [params, setParams] = useSearchParams();
  const vacancy = requestedVacancy(params.get("next"));
  const [autoFsp] = useState(() => params.get("import") === "fsp");
  useEffect(() => {
    if (active && params.has("import")) {
      const rest = new URLSearchParams(params);
      rest.delete("import");
      setParams(rest, { replace: true });
    }
  }, [active, params, setParams]);

  return (
    <>
      <PageHeader
        title={t("Мой профиль")}
        text={t("Работодатели видят профиль анонимно и приходят к вам сами — с вакансией и зарплатной вилкой.")}
      >
        <Link to="/cv" className={buttonClasses("secondary", "md")}>
          <FileText className="size-4" aria-hidden />
          {t("PDF-профиль")}
        </Link>
        <Link to={withNext(newImportPath, vacancy)} className={buttonClasses("secondary")}>
          {t("Пакетный импорт")}
        </Link>
      </PageHeader>
      {vacancy && (
        <div className="mb-6 flex flex-wrap items-center gap-3">
          <p className="text-sm text-muted">{t("Добавьте контакт и сохраните профиль, затем вернитесь к отклику.")}</p>
          <Link to={vacancy} className={buttonClasses("secondary", "sm")}>{t("Вернуться к вакансии")}</Link>
        </div>
      )}
      {error && <Alert>{errorMessage(error)}</Alert>}
      {!error && (!profile.data || !skills.data) && <LoadingBlock />}
      {profile.data && !profile.data.confirmed_grade && <OnboardingCard surveyed={Boolean(profile.data.specialization)} />}
      {profile.data && skills.data && (
        <div className="grid grid-cols-1 items-start gap-6 lg:grid-cols-[minmax(0,1fr)_320px]">
          <ProfileForm
            profile={profile.data}
            skills={skills.data}
            fspLinked={profile.data.verification_tier === "verified_fsp"}
            autoFsp={autoFsp}
            applied={applied}
          />
          <aside className="flex flex-col gap-6 lg:sticky lg:top-24">
            <GradeCard profile={profile.data} />
            <StatusCard profile={profile.data} />
            {fspEnabled && <FspPromoCard verified={profile.data.verification_tier === "verified_fsp"} />}
            <PrivacyCard profile={profile.data} />
            <DeleteAccountCard />
          </aside>
        </div>
      )}
    </>
  );
}

/** Главный шаг: без категории кандидат не попадает в выдачу работодателей. */
function OnboardingCard({ surveyed }: { surveyed: boolean }) {
  const t = useScreenCopy();
  return (
    <Card className="mb-6 flex flex-wrap items-center justify-between gap-4 border-accent/40 bg-accent/5">
      <div className="max-w-2xl">
        <CardTitle>{surveyed ? t("Подтвердите грейд тестом") : t("Пройдите опрос и тест")}</CardTitle>
        <p className="mt-1 text-sm text-muted">
          {t("Работодатели ищут кандидатов по категориям: специализация и грейд, подтверждённый тестом. Это 25 минут — и вы в выдаче.")}
        </p>
      </div>
      <Link to="/app/assessment" className={buttonClasses("primary", "md")}>
        {surveyed ? t("К тесту") : t("Начать")}
      </Link>
    </Card>
  );
}

/** Текущий грейд на «Основной информации»; тест и история — на подвкладке «Грейд». */
function GradeCard({ profile }: { profile: Profile }) {
  const { labels } = useFormats();
  const t = useScreenCopy();
  const confirmed = profile.confirmed_grade;
  return (
    <Card>
      <CardTitle>{t("Грейд")}</CardTitle>
      <p className="mt-3 text-2xl font-semibold">{confirmed ? labels.grade[confirmed] : t("Не подтверждён")}</p>
      <p className="mt-1 text-sm text-muted">
        {confirmed && profile.specialization
          ? `${t("{specialization} · подтверждён тестом", { specialization: labels.specialization[profile.specialization] })}${
              profile.assessment_score !== null && profile.assessment_score !== undefined
                ? t(", {score} из 100", { score: profile.assessment_score })
                : ""
            }`
          : profile.grade
            ? t("Заявлен: {level}. Подтвердите его тестом, чтобы попасть в каталог.", { level: labels.grade[profile.grade] })
            : t("Пройдите опрос и тест, чтобы попасть в каталог работодателей.")}
      </p>
      <Link to="/app/assessment" className={buttonClasses("secondary", "sm", "mt-4 w-full")}>
        {t("Подробнее")}
      </Link>
    </Card>
  );
}

function StatusCard({ profile }: { profile: Profile }) {
  const { labels } = useFormats();
  const t = useScreenCopy();
  const { percent } = completeness(profile);
  const verified = profile.verification_tier === "verified_fsp";
  return (
    <Card>
      <div className="flex items-center justify-between">
        <CardTitle>{t("Статус профиля")}</CardTitle>
        <CatalogBadge profile={profile} />
      </div>
      <p className="mt-3 text-sm">
        <Badge tone={searchTone[profile.search_status]}>{labels.searchStatus[profile.search_status]}</Badge>
      </p>
      <div className="mt-5">
        <div className="flex items-baseline justify-between text-sm">
          <span className="text-muted">{t("Заполненность")}</span>
          <span className="font-semibold tabular">{percent}%</span>
        </div>
        <div
          className="mt-2 h-2 overflow-hidden rounded-full bg-surface-2"
          role="progressbar"
          aria-valuenow={percent}
          aria-valuemin={0}
          aria-valuemax={100}
          aria-label={t("Заполненность профиля")}
        >
          <motion.div
            className="h-full rounded-full bg-accent"
            initial={{ scaleX: 0 }}
            animate={{ scaleX: percent / 100 }}
            style={{ originX: 0 }}
            transition={{ duration: 0.6, ease: "easeOut" }}
          />
        </div>
      </div>
      <ul className="mt-5 flex flex-col gap-2 text-sm">
        {CHECKS.map((check) => {
          const done = check.done(profile);
          const Icon = done ? CircleCheck : CircleDashed;
          return (
            <li key={check.label} className={done ? "flex items-center gap-2" : "flex items-center gap-2 text-muted"}>
              <Icon className={done ? "size-4 text-accent" : "size-4"} aria-hidden />
              {t(check.label)}
              <span className="sr-only">{done ? t("— заполнено") : t("— не заполнено")}</span>
            </li>
          );
        })}
      </ul>
      <div className="mt-5 border-t border-line pt-4 text-sm">
        <span className="text-muted">{t("Уровень подтверждения:") + " "}</span>
        {fspEnabled && <span className={verified ? "text-accent" : undefined}>{labels.tier[profile.verification_tier]}</span>}
      </div>
    </Card>
  );
}

function CatalogBadge({ profile }: { profile: Profile }) {
  const t = useScreenCopy();
  if (profile.is_hidden) return <Badge tone="warn">{t("Скрыт")}</Badge>;
  if (profile.search_status === "closed") return <Badge tone="neutral">{t("Не в каталоге")}</Badge>;
  return <Badge tone="success">{t("В каталоге")}</Badge>;
}

function FspPromoCard({ verified }: { verified: boolean }) {
  const t = useScreenCopy();
  return (
    <Card className="border-accent/30 bg-accent/5">
      <BadgeCheck className="size-6 text-accent" aria-hidden />
      <CardTitle className="mt-3">{verified ? t("Навыки подтверждены ФСП") : t("Паспорт навыков")}</CardTitle>
      <p className="mt-2 text-sm leading-relaxed text-muted">
        {verified
          ? t("Выпустите паспорт навыков — проверяемую ссылку для работодателей на любой площадке.")
          : t("Привяжите аккаунт ФСП — результаты соревнований подтвердят навыки и определят ваши категории.")}
      </p>
      <Link
        to="/app/fsp"
        className="mt-4 inline-flex h-10 w-full items-center justify-center gap-2 rounded-lg bg-accent text-sm font-medium text-on-accent hover:bg-accent-strong"
      >
        <Link2 className="size-4" aria-hidden />
        {verified ? t("К паспорту навыков") : t("Привязать ФСП")}
      </Link>
    </Card>
  );
}
