from typing import Annotated

from fastapi import APIRouter, Depends, Header, Path, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.auth import require_merchant
from app.api.deps.db import get_db
from app.api.deps.rate_limit import limit_merchant
from app.schemas.merchant import MerchantClaims
from app.schemas.payment_link import (
    IdempotencyKeyHeader,
    PaymentLinkCreate,
    PaymentLinkListQuery,
    PaymentLinkPage,
    PaymentLinkPath,
    PaymentLinkResponse,
)
from app.services.payment_links import PaymentLinkService

router = APIRouter(
    dependencies=[
        Depends(require_merchant),
        Depends(limit_merchant),
    ]
)


@router.post(
    "",
    response_model=PaymentLinkResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_payment_link(
    body: PaymentLinkCreate,
    response: Response,
    session: Annotated[AsyncSession, Depends(get_db)],
    claims: Annotated[MerchantClaims, Depends(require_merchant)],
    idempotency: Annotated[IdempotencyKeyHeader, Header()],
) -> PaymentLinkResponse:
    link, inserted = await PaymentLinkService().create(
        session,
        claims,
        body,
        idempotency.idempotency_key,
    )
    if not inserted:
        response.status_code = status.HTTP_200_OK
    return PaymentLinkResponse.model_validate(link)


@router.get("", response_model=PaymentLinkPage)
async def list_payment_links(
    query: Annotated[PaymentLinkListQuery, Query()],
    session: Annotated[AsyncSession, Depends(get_db)],
    claims: Annotated[MerchantClaims, Depends(require_merchant)],
) -> PaymentLinkPage:
    rows, next_cursor, has_more = await PaymentLinkService().list_links(
        session,
        claims,
        query,
    )
    return PaymentLinkPage(
        items=[PaymentLinkResponse.model_validate(row) for row in rows],
        next_cursor=next_cursor,
        has_more=has_more,
    )


@router.get("/{link_id}", response_model=PaymentLinkResponse)
async def get_payment_link(
    path: Annotated[PaymentLinkPath, Path()],
    session: Annotated[AsyncSession, Depends(get_db)],
    claims: Annotated[MerchantClaims, Depends(require_merchant)],
) -> PaymentLinkResponse:
    link = await PaymentLinkService().get(session, claims, path.link_id)
    return PaymentLinkResponse.model_validate(link)


@router.post("/{link_id}/cancel", response_model=PaymentLinkResponse)
async def cancel_payment_link(
    path: Annotated[PaymentLinkPath, Path()],
    session: Annotated[AsyncSession, Depends(get_db)],
    claims: Annotated[MerchantClaims, Depends(require_merchant)],
) -> PaymentLinkResponse:
    link = await PaymentLinkService().cancel(session, claims, path.link_id)
    return PaymentLinkResponse.model_validate(link)
