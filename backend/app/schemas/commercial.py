"""Версия тестовой цены, состояние подписки и проекция действующих прав."""

from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from app.models.commercial import BillingScope, PlanCode
from app.schemas.recruiter_contacts import CandidateContactPolicyOut
from app.services.commercial import CheckoutStatus, SubscriptionStatus


class CommercialRightsOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    scope: BillingScope
    scope_id: UUID
    plan: PlanCode
    version: int = Field(gt=0)
    rights: list[str]


class SubscriptionOut(CommercialRightsOut):
    status: SubscriptionStatus
    period_end: AwareDatetime | None
    cancel_at_period_end: bool
    checkout_allowed: bool
    cancel_allowed: bool
    test_billing_enabled: bool


class PlanVersionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    scope: BillingScope
    plan: PlanCode
    version: int = Field(gt=0)
    price_id: str | None
    amount_minor: int = Field(ge=0)
    currency: str
    period_days: int | None = Field(gt=0)
    rights: list[str]


class CommercialCatalogOut(BaseModel):
    purchase_mode: Literal["test"] = Field(
        description="Синтетический каталог. Доступность checkout — в снимке подписки."
    )
    plans: list[PlanVersionOut]
    candidate_contact_policy: CandidateContactPolicyOut


class CheckoutIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    price_id: str = Field(min_length=1, max_length=100)


class CheckoutOut(BaseModel):
    id: UUID
    scope: BillingScope
    scope_id: UUID
    plan: PlanCode
    version: int = Field(gt=0)
    price_id: str
    amount_minor: int = Field(gt=0)
    currency: str
    status: CheckoutStatus
