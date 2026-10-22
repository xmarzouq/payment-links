from collections.abc import AsyncIterator
from typing import Annotated

import httpx
from fastapi import Depends, FastAPI

from app.config import get_settings
from app.scenarios import SettleRequest, SettleResponse, settle_link


async def get_http_client() -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient() as client:
        yield client


app = FastAPI()


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/settle")
async def settle(
    body: SettleRequest,
    client: Annotated[httpx.AsyncClient, Depends(get_http_client)],
) -> SettleResponse:
    settings = get_settings()
    return await settle_link(
        body,
        client=client,
        url=settings.api_webhook_url,
        secret=settings.webhook_hmac_secret,
    )
