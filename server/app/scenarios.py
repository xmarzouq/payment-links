import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal, Self

import httpx
from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    model_serializer,
    model_validator,
)

from app.signing import dump_event, sign_body

ScenarioName = Literal[
    "success",
    "failure",
    "amount_mismatch",
    "bad_signature",
    "replay",
    "sequence",
]
SingleScenario = Literal[
    "success",
    "failure",
    "amount_mismatch",
    "bad_signature",
    "replay",
]
StepName = Literal["success", "failure"]
EventType = Literal["payment.succeeded", "payment.failed"]

DEFAULT_OCCURRED_AT = "2026-10-20T10:15:00Z"
_INT32_MAX = 2147483647

_EVENT_ID_PREFIX: dict[SingleScenario, str] = {
    "success": "evt_success_",
    "failure": "evt_failure_",
    "amount_mismatch": "evt_mismatch_",
    "bad_signature": "evt_badsig_",
    "replay": "evt_success_",
}
_EVENT_TYPE: dict[SingleScenario, EventType] = {
    "success": "payment.succeeded",
    "failure": "payment.failed",
    "amount_mismatch": "payment.succeeded",
    "bad_signature": "payment.succeeded",
    "replay": "payment.succeeded",
}


class SettleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    scenario: ScenarioName
    payment_link_id: str = Field(min_length=1, max_length=128)
    amount: int = Field(gt=0)
    event_id: str | None = Field(default=None, min_length=1, max_length=128)
    occurred_at: AwareDatetime | None = Field(default=None, strict=False)
    sequence: list[StepName] | None = Field(default=None, min_length=1, max_length=5)

    @model_validator(mode="after")
    def check_scenario_fields(self) -> Self:
        if self.scenario == "sequence":
            if self.sequence is None:
                raise ValueError("sequence is required when scenario is sequence")
        elif self.sequence is not None:
            raise ValueError("sequence must be null unless scenario is sequence")
        if self.scenario == "amount_mismatch" and self.amount >= _INT32_MAX:
            raise ValueError("amount_mismatch amount must be below 2147483647")
        return self


class Delivery(BaseModel):
    event_id: str
    http_status: int
    response_body: Any | None = None
    response_text: str | None = None

    @model_serializer(mode="wrap")
    def serialize_delivery(
        self,
        handler: Any,
    ) -> dict[str, Any]:
        data: dict[str, Any] = handler(self)
        if data.get("response_text") is None:
            data.pop("response_text", None)
        return data


class SettleResponse(BaseModel):
    scenario: ScenarioName
    deliveries: list[Delivery]


@dataclass(frozen=True)
class _Outbound:
    event_id: str
    payload: dict[str, Any]
    bad_signature: bool
    repeats: int


def _occurred_at_text(value: datetime | None) -> str:
    if value is None:
        return DEFAULT_OCCURRED_AT
    utc = value.astimezone(UTC)
    if utc.microsecond:
        return utc.strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    return utc.strftime("%Y-%m-%dT%H:%M:%SZ")


def _payload(
    *,
    event_id: str,
    event_type: EventType,
    payment_link_id: str,
    amount: int,
    occurred_at: str,
) -> dict[str, Any]:
    return {
        "event_id": event_id,
        "type": event_type,
        "payment_link_id": payment_link_id,
        "amount": amount,
        "occurred_at": occurred_at,
    }


def _sequence_jobs(request: SettleRequest, occurred_at: str) -> list[_Outbound]:
    steps = request.sequence
    if steps is None:
        raise ValueError("sequence is required when scenario is sequence")
    jobs: list[_Outbound] = []
    for index, step in enumerate(steps, start=1):
        event_id = f"evt_seq_{index}_{request.payment_link_id}"
        event_type: EventType = (
            "payment.succeeded" if step == "success" else "payment.failed"
        )
        jobs.append(
            _Outbound(
                event_id=event_id,
                payload=_payload(
                    event_id=event_id,
                    event_type=event_type,
                    payment_link_id=request.payment_link_id,
                    amount=request.amount,
                    occurred_at=occurred_at,
                ),
                bad_signature=False,
                repeats=1,
            )
        )
    return jobs


def _jobs(request: SettleRequest) -> list[_Outbound]:
    occurred_at = _occurred_at_text(request.occurred_at)
    scenario = request.scenario
    if scenario == "sequence":
        return _sequence_jobs(request, occurred_at)
    event_id = request.event_id
    if event_id is None:
        event_id = f"{_EVENT_ID_PREFIX[scenario]}{request.payment_link_id}"
    amount = request.amount + 1 if scenario == "amount_mismatch" else request.amount
    return [
        _Outbound(
            event_id=event_id,
            payload=_payload(
                event_id=event_id,
                event_type=_EVENT_TYPE[scenario],
                payment_link_id=request.payment_link_id,
                amount=amount,
                occurred_at=occurred_at,
            ),
            bad_signature=scenario == "bad_signature",
            repeats=2 if scenario == "replay" else 1,
        )
    ]


def _split_response(response: httpx.Response) -> tuple[Any | None, str | None]:
    if not response.content:
        return None, ""
    try:
        return json.loads(response.content), None
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None, response.text


async def settle_link(
    request: SettleRequest,
    *,
    client: httpx.AsyncClient,
    url: str,
    secret: str,
) -> SettleResponse:
    deliveries: list[Delivery] = []
    for job in _jobs(request):
        body = dump_event(job.payload)
        mac_secret = f"{secret}.bad" if job.bad_signature else secret
        signature = sign_body(mac_secret, body)
        headers = {
            "X-Signature": signature,
            "Content-Type": "application/json",
        }
        for _ in range(job.repeats):
            response = await client.post(url, content=body, headers=headers)
            response_body, response_text = _split_response(response)
            deliveries.append(
                Delivery(
                    event_id=job.event_id,
                    http_status=response.status_code,
                    response_body=response_body,
                    response_text=response_text,
                )
            )
    return SettleResponse(scenario=request.scenario, deliveries=deliveries)
