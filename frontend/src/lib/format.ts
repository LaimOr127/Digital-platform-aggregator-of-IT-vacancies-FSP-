// Подписи перечислений и форматирование значений для интерфейса.
import type {
  ApplicationStatus,
  CompanyStatus,
  Education,
  Grade,
  InterviewFormat,
  InterviewResult,
  InterviewStatus,
  OfferStatus,
  SearchStatus,
  Specialization,
  UserRole,
  VacancyStatus,
  VerificationTier,
  WorkFormat,
} from "../api/types";
import type { Locale } from "../i18n/LocaleProvider";

const money = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 0 });
const languageTags = { ru: "ru-RU", en: "en-US" };
const dateFields = { day: "numeric", month: "short" } as const;
const englishNumber = new Intl.NumberFormat("en-US", { maximumFractionDigits: 0 });
const englishRubles = new Intl.NumberFormat("en-US", { style: "currency", currency: "RUB", currencyDisplay: "code", maximumFractionDigits: 0 });
const yearsInEnglish = new Intl.NumberFormat("en-US", { style: "unit", unit: "year", unitDisplay: "long" });
const DAY_MS = 86_400_000;

/** Все суммы в сервисе — до вычета налогов (вакансии, приглашения, офферы, ожидания). */
export const SALARY_NOTE = "до вычета налогов";

export function formatSalaryRange(min?: number | null, max?: number | null, locale: Locale = "ru"): string {
  if (locale === "en") {
    if (min && max) return `${englishRubles.format(min)} – ${englishNumber.format(max)}`;
    if (min) return `From ${englishRubles.format(min)}`;
    if (max) return `Up to ${englishRubles.format(max)}`;
    return "Not specified";
  }
  if (min && max) return `${money.format(min)} – ${money.format(max)} ₽`;
  if (min) return `от ${money.format(min)} ₽`;
  if (max) return `до ${money.format(max)} ₽`;
  return "Не указана";
}

/** Стаж: «3,4 года», «1 год», «5 лет» (дробное — всегда «года»). */
export function formatYears(years: number, locale: Locale = "ru"): string {
  if (locale === "en") return yearsInEnglish.format(years);
  if (!Number.isInteger(years)) return `${String(years).replace(".", ",")} года`;
  const last = years % 10;
  const lastTwo = years % 100;
  const word =
    last === 1 && lastTwo !== 11 ? "год" : last >= 2 && last <= 4 && (lastTwo < 12 || lastTwo > 14) ? "года" : "лет";
  return `${years} ${word}`;
}

export function formatDate(iso: string, locale: Locale = "ru", timeZone?: string): string {
  return new Intl.DateTimeFormat(languageTags[locale], { ...dateFields, year: "numeric", timeZone }).format(new Date(iso));
}

export function formatDateTime(iso: string, locale: Locale = "ru", timeZone?: string): string {
  return new Intl.DateTimeFormat(languageTags[locale], {
    ...dateFields,
    hour: "2-digit",
    minute: "2-digit",
    timeZone,
  }).format(new Date(iso));
}

export function daysLeft(iso: string | null | undefined, now: Date = new Date()): number | null {
  if (!iso) return null;
  return Math.max(0, Math.ceil((new Date(iso).getTime() - now.getTime()) / DAY_MS));
}

export const labels = {
  specialization: {
    backend: "Бэкенд-разработка",
    frontend: "Фронтенд-разработка",
    mobile: "Мобильная разработка",
    data: "Данные и машинное обучение",
    devops: "DevOps и инфраструктура",
    qa: "Тестирование",
    security: "Информационная безопасность",
  } satisfies Record<Specialization, string>,
  grade: {
    intern: "Стажёр",
    junior: "Junior",
    middle: "Middle",
    senior: "Senior",
    lead: "Lead",
  } satisfies Record<Grade, string>,
  workFormat: {
    office: "Офис",
    hybrid: "Гибрид",
    remote: "Удалённо",
  } satisfies Record<WorkFormat, string>,
  education: {
    secondary: "Среднее общее",
    vocational: "Среднее профессиональное",
    incomplete_higher: "Неоконченное высшее",
    bachelor: "Высшее — бакалавриат",
    specialist: "Высшее — специалитет",
    master: "Высшее — магистратура",
    phd: "Учёная степень",
  } satisfies Record<Education, string>,
  vacancyStatus: {
    draft: "Черновик",
    active: "Опубликована",
    closed: "Закрыта",
    blocked: "Заблокирована",
  } satisfies Record<VacancyStatus, string>,
  companyStatus: {
    pending: "На модерации",
    approved: "Одобрена",
    blocked: "Заблокирована",
  } satisfies Record<CompanyStatus, string>,
  applicationStatus: {
    sent: "Отправлено",
    viewed: "Просмотрено",
    accepted: "Принято",
    declined: "Отклонено",
    withdrawn: "Отозвано",
    expired: "Истекло",
  } satisfies Record<ApplicationStatus, string>,
  offerStatus: {
    sent: "Ждёт ответа",
    accepted: "Принят",
    declined: "Отклонён",
    withdrawn: "Отозван",
    expired: "Истёк",
  } satisfies Record<OfferStatus, string>,
  searchStatus: {
    active: "Активно ищу работу",
    open: "Рассматриваю предложения",
    closed: "Не ищу работу",
  } satisfies Record<SearchStatus, string>,
  interviewStatus: {
    invited: "Ждёт выбора времени",
    scheduled: "Назначено",
    declined: "Кандидат отказался",
    cancelled: "Отменено",
    completed: "Состоялось",
    expired: "Истекло",
  } satisfies Record<InterviewStatus, string>,
  interviewResult: {
    passed: "Успешно",
    failed: "Не подошёл",
  } satisfies Record<InterviewResult, string>,
  interviewFormat: {
    online: "Онлайн",
    office: "В офисе",
  } satisfies Record<InterviewFormat, string>,
  role: {
    candidate: "Кандидат",
    employer: "Работодатель",
    admin: "Администратор",
  } satisfies Record<UserRole, string>,
  tier: {
    self_declared: "Заявлено кандидатом",
    resume_parsed: "Подтверждено резюме",
    verified_fsp: "Подтверждено ФСП",
  } satisfies Record<VerificationTier, string>,
};

export const englishLabels: typeof labels = {
  specialization: {
    backend: "Backend development",
    frontend: "Frontend development",
    mobile: "Mobile development",
    data: "Data and machine learning",
    devops: "DevOps and infrastructure",
    qa: "Quality assurance",
    security: "Information security",
  },
  grade: { intern: "Intern", junior: "Junior", middle: "Middle", senior: "Senior", lead: "Lead" },
  workFormat: { office: "On-site", hybrid: "Hybrid", remote: "Remote" },
  education: {
    secondary: "Secondary education", vocational: "Vocational education", incomplete_higher: "Some university study",
    bachelor: "Bachelor’s degree", specialist: "Specialist degree", master: "Master’s degree", phd: "Doctorate",
  },
  vacancyStatus: { draft: "Draft", active: "Published", closed: "Closed", blocked: "Blocked" },
  companyStatus: { pending: "Under review", approved: "Approved", blocked: "Blocked" },
  applicationStatus: { sent: "Sent", viewed: "Viewed", accepted: "Accepted", declined: "Declined", withdrawn: "Withdrawn", expired: "Expired" },
  offerStatus: { sent: "Awaiting reply", accepted: "Accepted", declined: "Declined", withdrawn: "Withdrawn", expired: "Expired" },
  searchStatus: { active: "Actively looking", open: "Open to offers", closed: "Not looking" },
  interviewStatus: { invited: "Awaiting time selection", scheduled: "Scheduled", declined: "Candidate declined", cancelled: "Cancelled", completed: "Completed", expired: "Expired" },
  interviewResult: { passed: "Passed", failed: "Unsuccessful" },
  interviewFormat: { online: "Online", office: "On-site" },
  role: { candidate: "Candidate", employer: "Employer", admin: "Administrator" },
  tier: { self_declared: "Self-reported", resume_parsed: "Résumé verified", verified_fsp: "FSP verified" },
};

export const tierLabels: Record<string, string> = {
  elite: "Высший уровень",
  advanced: "Продвинутый уровень",
  base: "Базовый уровень",
};

export const levelLabels: Record<string, string> = {
  regional: "Региональный",
  national: "Всероссийский",
  international: "Международный",
};

/** Итог участия: место, финал или участие. */
export function outcomeLabel(place: number | null | undefined, stage: string): string {
  if (place) return `${place} место`;
  return stage === "final" ? "Финалист" : "Участник";
}

export function options<K extends string>(map: Record<K, string>): { value: K; label: string }[] {
  return (Object.keys(map) as K[]).map((value) => ({ value, label: map[value] }));
}
