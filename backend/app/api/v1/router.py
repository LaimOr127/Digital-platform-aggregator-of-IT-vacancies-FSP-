"""Корневой роутер v1: подключает порталы кандидата, работодателя и админа."""

from fastapi import APIRouter

from app.api.v1 import (
    account,
    account_experience,
    admin,
    admin_ai,
    ai_assist,
    applications,
    assessment,
    auth,
    candidate,
    candidate_interviews,
    candidate_offers,
    catalog,
    client_api,
    commercial,
    employer,
    employer_interviews,
    external_identity,
    fsp,
    health,
    import_batches,
    insights,
    profile_import,
    public,
    recruiter_contacts,
    tasks,
    updates,
)
from app.core.errors import ERROR_RESPONSES

api_router = APIRouter(prefix="/api/v1", responses=ERROR_RESPONSES)
for module in (
    health,
    auth,
    account,
    account_experience,
    candidate,
    assessment,
    ai_assist,
    profile_import,
    fsp,
    external_identity,
    import_batches,
    applications,
    candidate_interviews,
    candidate_offers,
    employer,
    employer_interviews,
    catalog,
    tasks,
    insights,
    updates,
    admin,
    admin_ai,
    public,
    recruiter_contacts,
    commercial,
    client_api,
):
    api_router.include_router(module.router)
