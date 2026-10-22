from app.schemas.base import BaseSchema


class ErrorDetail(BaseSchema):
    code: str
    message: str
