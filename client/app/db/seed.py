import hashlib
import logging
from uuid import UUID

from sqlalchemy import bindparam, text
from sqlalchemy.dialects.postgresql import UUID as PG_UUID

from app.core.config import Settings, get_settings
from app.db.session import get_session_factory

logger = logging.getLogger(__name__)

_UPSERT_MERCHANT = text(
    """
    INSERT INTO merchants (id, display_name, api_key_id, api_key_sha256)
    VALUES (:id, :name, :key_id, :sha)
    ON CONFLICT (id) DO UPDATE
    SET display_name = EXCLUDED.display_name,
        api_key_id = EXCLUDED.api_key_id,
        api_key_sha256 = EXCLUDED.api_key_sha256
    """
).bindparams(
    bindparam("id", type_=PG_UUID(as_uuid=True)),
    bindparam("key_id", type_=PG_UUID(as_uuid=True)),
)


def _sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _require_dev_key(value: str | None, name: str) -> str:
    if value is None or value == "":
        raise RuntimeError(f"{name} is required when APP_ENV=dev")
    return value


async def seed_dev_merchants() -> None:
    settings = get_settings()
    if settings.app_env != "dev":
        return
    await _insert_dev_merchants(settings)


async def _insert_dev_merchants(settings: Settings) -> None:
    key_a = _require_dev_key(settings.dev_merchant_a_api_key, "DEV_MERCHANT_A_API_KEY")
    key_b = _require_dev_key(settings.dev_merchant_b_api_key, "DEV_MERCHANT_B_API_KEY")
    rows = (
        {
            "id": settings.dev_merchant_a_id,
            "name": settings.dev_merchant_a_name,
            "key_id": settings.dev_merchant_a_key_id,
            "sha": _sha256_hex(key_a),
        },
        {
            "id": settings.dev_merchant_b_id,
            "name": settings.dev_merchant_b_name,
            "key_id": settings.dev_merchant_b_key_id,
            "sha": _sha256_hex(key_b),
        },
    )
    factory = get_session_factory()
    async with factory() as session:
        for row in rows:
            await session.execute(_UPSERT_MERCHANT, row)
        await session.commit()
    _log_seeded(settings.dev_merchant_a_id, settings.dev_merchant_b_id)


def _log_seeded(merchant_a_id: UUID, merchant_b_id: UUID) -> None:
    logger.info("seeded dev merchants %s %s", merchant_a_id, merchant_b_id)
