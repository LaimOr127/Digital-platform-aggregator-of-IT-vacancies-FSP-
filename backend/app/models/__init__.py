"""Реестр моделей: импорт здесь регистрирует все таблицы в Base.metadata (нужно Alembic)."""

from app.models.account_experience import AccountOnboarding, AccountPreferences
from app.models.account_identity import ExternalIdentity, OAuthIntent
from app.models.ai_provider import AiProvider
from app.models.application import Application
from app.models.assessment import Assessment
from app.models.audit import AuditLog
from app.models.auto_response import (
    AutoResponseEvent,
    AutoResponseIntent,
    AutoResponsePreview,
    AutoResponseSettings,
    AutoResponseVacancyFacts,
)
from app.models.base import Base
from app.models.candidate import CandidateProfile, Skill, profile_skills
from app.models.category import Category, candidate_categories
from app.models.client_api import (
    ClientApiDailyUsage,
    ClientApiEntitlement,
    ClientApiKey,
    ClientApiReadReceipt,
)
from app.models.commercial import (
    CommercialCheckout,
    CommercialDelivery,
    CommercialPlanVersion,
    CommercialPrice,
    CommercialSubject,
    CommercialSubscription,
    CommercialTransition,
)
from app.models.company import CompanyMember, EmployerCompany
from app.models.fsp import FspAchievement, FspLink, FspVerification
from app.models.interview import Interview
from app.models.notify import EmailToken, OutboxMessage
from app.models.offer import ContactReveal, Offer
from app.models.passport import Passport
from app.models.profile_import_batch import (
    ProfileImportAttempt,
    ProfileImportBatch,
    ProfileImportItem,
    ProfileImportRequest,
    ProviderGrant,
)
from app.models.recruiter_contacts import (
    ContactQuotaWindow,
    ContactRecipient,
    ContactTimezoneChange,
    RecruiterContactChannel,
    RecruiterContactOpening,
)
from app.models.task import EmployerTask, TaskAnswer
from app.models.user import RefreshToken, SectionView, User
from app.models.vacancy import Vacancy, VacancyComplaint, vacancy_skills

__all__ = [
    "AccountOnboarding",
    "AccountPreferences",
    "AiProvider",
    "Application",
    "Assessment",
    "AuditLog",
    "AutoResponseEvent",
    "AutoResponseIntent",
    "AutoResponsePreview",
    "AutoResponseSettings",
    "AutoResponseVacancyFacts",
    "Base",
    "CandidateProfile",
    "Category",
    "ClientApiDailyUsage",
    "ClientApiEntitlement",
    "ClientApiKey",
    "ClientApiReadReceipt",
    "CommercialCheckout",
    "CommercialDelivery",
    "CommercialPlanVersion",
    "CommercialPrice",
    "CommercialSubject",
    "CommercialSubscription",
    "CommercialTransition",
    "CompanyMember",
    "ContactQuotaWindow",
    "ContactRecipient",
    "ContactReveal",
    "ContactTimezoneChange",
    "EmailToken",
    "EmployerCompany",
    "EmployerTask",
    "ExternalIdentity",
    "FspAchievement",
    "FspLink",
    "FspVerification",
    "Interview",
    "OAuthIntent",
    "Offer",
    "OutboxMessage",
    "Passport",
    "ProfileImportAttempt",
    "ProfileImportBatch",
    "ProfileImportItem",
    "ProfileImportRequest",
    "ProviderGrant",
    "RecruiterContactChannel",
    "RecruiterContactOpening",
    "RefreshToken",
    "SectionView",
    "Skill",
    "TaskAnswer",
    "User",
    "Vacancy",
    "VacancyComplaint",
    "candidate_categories",
    "profile_skills",
    "vacancy_skills",
]
