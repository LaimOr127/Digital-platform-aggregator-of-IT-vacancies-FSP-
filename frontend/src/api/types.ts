// Типы домена из OpenAPI-схемы бэка (src/api/schema.d.ts генерируется: npm run gen:api).
import type { components, paths } from "./schema";

type Schemas = components["schemas"];

export type Me = Schemas["MeOut"];
export type UserRole = Schemas["UserRole"];
export type AccountPreferences = Schemas["PreferencesOut"];
export type PreferencesPatch = Schemas["PreferencesPatch"];
export type PreferencesInitializePatch = Schemas["PreferencesInitializePatch"];
export type OnboardingProgress = Schemas["OnboardingOut"];
export type OnboardingPatch = Schemas["OnboardingPatch"];
export type OnboardingStep = Schemas["OnboardingStep"];
export type OnboardingAction = paths["/api/v1/account/onboarding/actions"]["post"]["requestBody"]["content"]["application/json"];
export type TokenOut = Schemas["TokenOut"];
export type CandidateRegisterIn = Schemas["CandidateRegisterIn"];
export type EmployerRegisterIn = Schemas["EmployerRegisterIn"];
export type LoginIn = Schemas["LoginIn"];
export type Accepted = Schemas["AcceptedOut"];
export type Profile = Schemas["ProfileOut"];
export type ProfileUpdate = Schemas["ProfileUpdateIn"];
export type Skill = Schemas["SkillOut"];
export type Grade = Schemas["Grade"];
export type WorkFormat = Schemas["WorkFormat"];
export type Education = Schemas["Education"];
export type VerificationTier = Schemas["VerificationTier"];
export type Company = Schemas["CompanyOut"];
export type CompanyStatus = Schemas["CompanyStatus"];
export type Vacancy = Schemas["VacancyOut"];
export type VacancyStatus = Schemas["VacancyStatus"];
export type VacancyCreate = Schemas["VacancyCreateIn"];
export type VacancyUpdate = Schemas["VacancyUpdateIn"];
export type Page<T> = { items: T[]; next_cursor: string | null };
export type FspStatus = Schemas["FspStatusOut"];
export type FspLinkStart = Schemas["FspLinkStartOut"];
export type Achievement = Schemas["AchievementOut"];
export type Category = Schemas["CategoryOut"];
export type Passport = Schemas["PassportOut"];
export type PassportVerify = Schemas["PassportVerifyOut"];

export type MfaChallenge = Schemas["MfaChallengeOut"];
export type MfaSetup = Schemas["MfaSetupOut"];
export type LoginResult = TokenOut | MfaChallenge;
export type AdminVacancy = Schemas["AdminVacancyOut"];
export type AdminUser = Schemas["AdminUserOut"];
export type AuditEntry = Schemas["AuditEntryOut"];
export type ModerationAction = Schemas["ModerationIn"]["action"];
export type CatalogCategory = Schemas["CatalogCategoryOut"];
export type FspCategory = Schemas["FspCategoryOut"];
export type CandidateCard = Schemas["CandidateCardOut"];
export type OfferCreate = Schemas["OfferCreateIn"];
export type Offer = Schemas["OfferOut"];
export type EmployerOffer = Schemas["EmployerOfferOut"];
export type OfferStatus = Schemas["OfferStatus"];
export type OfferContacts = Schemas["OfferContactsOut"];
export type CatalogFilters = {
  /** категория «специализация:грейд», например backend:middle */
  category?: string;
  specialization?: Specialization;
  grade?: Grade;
  work_format?: WorkFormat;
  /** живёт в городе или готов к переезду */
  city?: string;
  /** все выбранные навыки */
  skill?: string[];
  search_status?: SearchStatus;
  confirmed_only?: boolean;
  fsp_only?: boolean;
  fsp_category?: string;
  /** сортировать по соответствию этой вакансии */
  vacancy_id?: string;
  sort?: "experience_desc";
};

/** Содержимое паспорта (подписанный JSON, версия 2). */
export type PassportPayload = {
  version: number;
  passport_id: string;
  issuer: string;
  demo?: boolean;
  issued_at: string;
  expires_at?: string;
  /** source: fsp — имя подтверждено ФСП; self — указано кандидатом */
  holder: { name: string | null; source?: "fsp" | "self" | null };
  title: string | null;
  grade: Grade | null;
  skills: string[];
  verification_tier: VerificationTier;
  fsp: { athlete_id: string | null; rank: string | null; achievements: { discipline: string; summary: string }[] };
  categories: string[];
};

export type SearchStatus = Schemas["SearchStatus"];
// поля со значением по умолчанию сервер отдаёт всегда (в схеме OpenAPI они необязательные)
export type ProfileDraft = Required<Schemas["ProfileDraftOut"]>;
export type ImportCapabilities = Schemas["ImportCapabilitiesOut"];

export type Match = Schemas["MatchOut"];
export type Interview = Schemas["InterviewOut"];
export type EmployerInterview = Schemas["EmployerInterviewOut"];
export type InterviewStatus = Schemas["InterviewStatus"];
export type InterviewResult = Schemas["InterviewResult"];
export type InterviewFormat = Schemas["InterviewFormat"];
export type InterviewInvite = Schemas["InterviewInviteIn"];
export type AiProvider = Schemas["AiProviderOut"];
export type AiProviderInput = Schemas["AiProviderIn"];
export type AiProviderUpdate = Schemas["AiProviderUpdate"];
export type AiProviderKind = Schemas["AiProviderKind"];
export type AiTest = Schemas["AiTestOut"];
export type SalaryBand = Schemas["SalaryBandOut"];
export type SalaryRadar = Schemas["SalaryRadarOut"];
export type Growth = Schemas["GrowthOut"];
export type SkillShare = Schemas["SkillShareOut"];
export type Specialization = Schemas["Specialization"];
export type Dictionaries = Schemas["DictionariesOut"];
export type SurveyInput = Schemas["SurveyIn"];
export type AssessmentState = Schemas["AssessmentStateOut"];
export type Attempt = Schemas["AttemptOut"];
export type AttemptResult = Schemas["AttemptResultOut"];
export type Question = Schemas["QuestionOut"];
export type PreviewQuestion = Schemas["PreviewQuestionOut"];
export type Application = Schemas["ApplicationOut"];
export type EmployerApplication = Schemas["EmployerApplicationOut"];
export type ApplicationStatus = Schemas["ApplicationStatus"];
export type ApplicationDirection = Schemas["ApplicationDirection"];
export type InvitationInput = Schemas["InvitationIn"];
export type BoardVacancy = Schemas["BoardVacancyOut"];
export type CompanyUpdate = Schemas["CompanyUpdateIn"];
export type BoardFilters = {
  specialization?: Specialization;
  grade?: Grade;
  work_format?: WorkFormat;
  skill?: string;
  q?: string;
};
export type EmployerTask = Schemas["TaskOut"];
export type TaskInput = Schemas["TaskIn"];
export type CurrentTask = Schemas["CurrentTaskOut"];
export type TaskAnswer = Schemas["TaskAnswerOut"];
export type MyTaskAnswer = Schemas["MyTaskAnswerOut"];
export type CandidateUpdates = Schemas["CandidateUpdatesOut"];
export type ComplaintInput = Schemas["ComplaintIn"];
export type Suggestion = Schemas["SuggestionOut"];
export type AiReview = Schemas["AiReviewOut"];
export type AiStatus = Schemas["AiStatusOut"];
export type ComplaintReason = Schemas["ComplaintReason"];
export type EmployerUpdates = Schemas["EmployerUpdatesOut"];
export type CandidateSection = Schemas["CandidateSeenIn"]["section"];
export type EmployerSection = Schemas["EmployerSeenIn"]["section"];
export type OfferedTask = Schemas["OfferedTaskOut"];
