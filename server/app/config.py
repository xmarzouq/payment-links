from functools import lru_cache

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    api_webhook_url: str
    webhook_hmac_secret: str = Field(min_length=16)
    host: str = "127.0.0.1"
    port: int = 8001

    @field_validator("host")
    @classmethod
    def host_must_be_loopback(cls, value: str) -> str:
        if value != "127.0.0.1":
            raise ValueError("host must be 127.0.0.1")
        return value


@lru_cache
def get_settings() -> Settings:
    return Settings()
