import hashlib
from typing import Annotated

from fastapi import Depends, HTTPException
from fastapi.security import APIKeyHeader
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.db import get_db
from app.db.repos.merchants import MerchantRepository
from app.schemas.merchant import MerchantClaims

_api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)


def _sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


async def require_merchant(
    session: Annotated[AsyncSession, Depends(get_db)],
    api_key: Annotated[str | None, Depends(_api_key_header)],
) -> MerchantClaims:
    if api_key is None or api_key == "":
        raise HTTPException(
            status_code=401,
            detail={"code": "missing_api_key", "message": "Missing API key"},
        )
    digest = _sha256_hex(api_key)
    row = await MerchantRepository().get_by_key_sha256(session, digest)
    if row is None:
        raise HTTPException(
            status_code=401,
            detail={"code": "invalid_api_key", "message": "Invalid API key"},
        )
    return MerchantClaims(
        merchant_id=row.id,
        display_name=row.display_name,
        key_id=row.api_key_id,
    )
