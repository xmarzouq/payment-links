from fastapi import APIRouter

from app.api.v1.payment_links import router as payment_links_router
from app.api.v1.webhooks import router as webhooks_router

router = APIRouter()
router.include_router(
    payment_links_router,
    prefix="/payment-links",
    tags=["payment-links"],
)
router.include_router(
    webhooks_router,
    prefix="/webhooks",
    tags=["webhooks"],
)
