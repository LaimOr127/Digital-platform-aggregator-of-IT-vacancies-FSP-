from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header

from app.api.deps import PrincipalDep, SessionDep
from app.core.errors import ErrorOut
from app.schemas.commercial import (
    CheckoutIn,
    CheckoutOut,
    CommercialCatalogOut,
    CommercialRightsOut,
    SubscriptionOut,
)
from app.schemas.recruiter_contacts import CANDIDATE_CONTACT_POLICY
from app.services.commercial import CommercialService

router = APIRouter(prefix="/account/commercial", tags=["commercial"])
_TEST_MODE = {503: {"model": ErrorOut, "description": "Тестовые операции отключены"}}


def _service(session: SessionDep, principal: PrincipalDep) -> CommercialService:
    return CommercialService(session, principal)


ServiceDep = Annotated[CommercialService, Depends(_service)]


@router.get("/catalog", operation_id="getCommercialCatalog")
async def get_catalog(service: ServiceDep) -> CommercialCatalogOut:
    """Синтетические цены в минимальных денежных единицах. Выбор версии закрепляется price_id."""
    return CommercialCatalogOut(
        purchase_mode="test",
        plans=await service.get_catalog(),
        candidate_contact_policy=CANDIDATE_CONTACT_POLICY,
    )


@router.get("/subscription", operation_id="getCommercialSubscription")
async def get_subscription(service: ServiceDep) -> SubscriptionOut:
    return await service.get_subscription()


@router.get("/rights", operation_id="getCommercialRights")
async def get_rights(service: ServiceDep) -> CommercialRightsOut:
    return CommercialRightsOut.model_validate(await service.get_subscription())


@router.post("/checkout", operation_id="createTestCheckout", responses=_TEST_MODE)
async def create_checkout(
    data: CheckoutIn,
    service: ServiceDep,
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key")],
) -> CheckoutOut:
    """Создать тестовую попытку по версии цены. Checkout сохраняет текущие права."""
    return await service.create_checkout(price_id=data.price_id, idempotency_key=idempotency_key)


@router.get("/checkout/{checkout_id}", operation_id="getTestCheckout")
async def get_checkout(checkout_id: UUID, service: ServiceDep) -> CheckoutOut:
    return await service.get_checkout(checkout_id)


@router.post("/subscription/cancel", operation_id="cancelTestSubscription", responses=_TEST_MODE)
async def cancel_subscription(service: ServiceDep) -> SubscriptionOut:
    """Отмена продления. Действующие права сохраняются до конца периода."""
    return await service.cancel_subscription()
