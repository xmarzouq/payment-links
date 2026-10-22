from typing import Literal

from app.schemas.base import BaseSchema


class HealthResponse(BaseSchema):
    status: Literal["ok"]


class ReadyResponse(BaseSchema):
    status: Literal["ok", "degraded"]
    postgres: Literal["up", "down"]
    redis: Literal["up", "down"]
