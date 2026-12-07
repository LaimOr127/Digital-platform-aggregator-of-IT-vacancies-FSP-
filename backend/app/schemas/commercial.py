"""Версия тестовой цены, состояние подписки и проекция действующих прав."""

from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

BillingScope = Literal["candidate_account", "company_org"]
Plan = Literal["free", "plus"]


class CommercialRightsOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    scope: BillingScope
    scope_id: UUID
    plan: Plan
    version: int = Field(gt=0)
    rights: list[str]


class SubscriptionOut(CommercialRightsOut):
    status: Literal["free", "active", "expired"]
    period_end: AwareDatetime | None
    cancel_at_period_end: bool


class PlanVersionOut(BaseModel):
    scope: BillingScope
    plan: Plan
    version: int = Field(gt=0)
    price_id: str | None
    amount_minor: int = Field(ge=0)
    currency: str
    period_days: int | None = Field(gt=0)
    rights: list[str]
