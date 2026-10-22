from functools import lru_cache
from typing import Literal
from uuid import UUID

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: Literal["dev", "test", "prod"]
    log_level: str = "INFO"
    database_dsn: str
    redis_url: str
    webhook_hmac_secret: str = Field(min_length=16)
    merchant_rate_limit_max: int = 60
    merchant_rate_limit_window_seconds: int = 60
    webhook_max_body_bytes: int = 65536
    dev_merchant_a_id: UUID = UUID("11111111-1111-4111-8111-111111111111")
    dev_merchant_a_key_id: UUID = UUID("22222222-2222-4222-8222-222222222222")
    dev_merchant_a_name: str = "Dev Merchant A"
    dev_merchant_a_api_key: str | None = None
    dev_merchant_b_id: UUID = UUID("33333333-3333-4333-8333-333333333333")
    dev_merchant_b_key_id: UUID = UUID("44444444-4444-4444-8444-444444444444")
    dev_merchant_b_name: str = "Dev Merchant B"
    dev_merchant_b_api_key: str | None = None


@lru_cache
def get_settings() -> Settings:
    return Settings()
