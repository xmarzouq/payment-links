import json
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.db import get_db
from app.core.config import get_settings
from app.schemas.webhook import WebhookPayload, WebhookResponse
from app.services.webhooks import WebhookService
from app.utils.hmac import verify_webhook_signature

router = APIRouter()


def invalid_signature() -> HTTPException:
    return HTTPException(
        status_code=401,
        detail={"code": "invalid_signature", "message": "Invalid signature"},
    )


def body_too_large() -> HTTPException:
    return HTTPException(
        status_code=413,
        detail={"code": "body_too_large", "message": "Request body is too large"},
    )


def invalid_payload() -> HTTPException:
    return HTTPException(
        status_code=422,
        detail={"code": "invalid_payload", "message": "Invalid payload"},
    )


async def read_capped(request: Request, limit: int) -> bytes:
    declared = request.headers.get("content-length")
    if declared is not None:
        try:
            size = int(declared)
        except ValueError:
            size = None
        if size is not None and size > limit:
            raise body_too_large()
    parts: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > limit:
            raise body_too_large()
        parts.append(chunk)
    return b"".join(parts)


def parse_payload(body: bytes) -> WebhookPayload:
    try:
        loaded = json.loads(body)
        return WebhookPayload.model_validate(loaded)
    except (json.JSONDecodeError, UnicodeDecodeError, ValidationError) as exc:
        raise invalid_payload() from exc


@router.post("/provider", response_model=WebhookResponse)
async def provider_webhook(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_db)],
) -> WebhookResponse:
    settings = get_settings()
    body = await read_capped(request, settings.webhook_max_body_bytes)
    signature = request.headers.get("x-signature")
    if not verify_webhook_signature(
        secret=settings.webhook_hmac_secret,
        body=body,
        provided=signature,
    ):
        raise invalid_signature()
    payload = parse_payload(body)
    result = await WebhookService().handle(session, body=body, payload=payload)
    return result.response
