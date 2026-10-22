import json

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.main import app, get_http_client
from app.scenarios import SettleRequest, settle_link
from tests.support import LINK_ID, SECRET, WEBHOOK_URL, RecordingClient, applied


def _request(**overrides: object) -> SettleRequest:
    payload: dict[str, object] = {
        "scenario": "success",
        "payment_link_id": LINK_ID,
        "amount": 15000,
    }
    payload.update(overrides)
    return SettleRequest.model_validate(payload)


async def test_sequence_posts_failure_then_success() -> None:
    phases: list[str] = []
    seen: list[dict[str, object]] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        phases.append("start")
        if phases.count("start") > phases.count("end") + 1:
            raise AssertionError("next post started before the previous returned")
        seen.append(json.loads(request.content))
        phases.append("end")
        return applied(request)

    client = RecordingClient(handler)
    result = await settle_link(
        _request(
            scenario="sequence", sequence=["failure", "success"], event_id="evt_ignored"
        ),
        client=client,
        url=WEBHOOK_URL,
        secret=SECRET,
    )

    assert [item["type"] for item in seen] == ["payment.failed", "payment.succeeded"]
    assert [item["event_id"] for item in seen] == [
        f"evt_seq_1_{LINK_ID}",
        f"evt_seq_2_{LINK_ID}",
    ]
    assert [item["amount"] for item in seen] == [15000, 15000]
    assert phases == ["start", "end", "start", "end"]
    assert [item.event_id for item in result.deliveries] == [
        f"evt_seq_1_{LINK_ID}",
        f"evt_seq_2_{LINK_ID}",
    ]


async def test_amount_mismatch_adds_one() -> None:
    client = RecordingClient(applied)
    await settle_link(
        _request(scenario="amount_mismatch"),
        client=client,
        url=WEBHOOK_URL,
        secret=SECRET,
    )

    payload = json.loads(client.requests[0].content)
    assert payload["amount"] == 15001
    assert payload["type"] == "payment.succeeded"
    assert payload["event_id"] == f"evt_mismatch_{LINK_ID}"
    assert len(client.requests) == 1


async def test_default_occurred_at_is_fixed() -> None:
    client = RecordingClient(applied)
    await settle_link(
        _request(scenario="failure"),
        client=client,
        url=WEBHOOK_URL,
        secret=SECRET,
    )

    payload = json.loads(client.requests[0].content)
    assert payload["occurred_at"] == "2026-10-20T10:15:00Z"
    assert payload["type"] == "payment.failed"
    assert payload["event_id"] == f"evt_failure_{LINK_ID}"
    assert payload["amount"] == 15000


async def test_caller_occurred_at_is_sent_unchanged() -> None:
    client = RecordingClient(applied)
    await settle_link(
        _request(
            scenario="sequence",
            sequence=["failure", "success"],
            occurred_at="2026-10-19T08:00:00Z",
        ),
        client=client,
        url=WEBHOOK_URL,
        secret=SECRET,
    )

    payloads = [json.loads(request.content) for request in client.requests]
    assert [item["occurred_at"] for item in payloads] == [
        "2026-10-19T08:00:00Z",
        "2026-10-19T08:00:00Z",
    ]


async def test_non_json_downstream_body_is_text() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, text="nope")

    client = RecordingClient(handler)
    result = await settle_link(
        _request(),
        client=client,
        url=WEBHOOK_URL,
        secret=SECRET,
    )

    delivery = result.deliveries[0]
    assert delivery.http_status == 401
    assert delivery.response_body is None
    assert delivery.response_text == "nope"


def test_amount_mismatch_at_int_max_does_not_post(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("API_WEBHOOK_URL", WEBHOOK_URL)
    monkeypatch.setenv("WEBHOOK_HMAC_SECRET", SECRET)
    get_settings.cache_clear()
    posted: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        posted.append(request)
        return applied(request)

    async def override_client():
        async with RecordingClient(handler) as client:
            yield client

    app.dependency_overrides[get_http_client] = override_client
    try:
        response = TestClient(app).post(
            "/settle",
            json={
                "scenario": "amount_mismatch",
                "payment_link_id": LINK_ID,
                "amount": 2147483647,
            },
        )
    finally:
        app.dependency_overrides.clear()
        get_settings.cache_clear()

    assert response.status_code == 422
    assert posted == []


def test_health() -> None:
    response = TestClient(app).get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_settle_returns_downstream_json(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("API_WEBHOOK_URL", WEBHOOK_URL)
    monkeypatch.setenv("WEBHOOK_HMAC_SECRET", SECRET)
    get_settings.cache_clear()

    async def override_client():
        async with RecordingClient(applied) as client:
            yield client

    app.dependency_overrides[get_http_client] = override_client
    try:
        response = TestClient(app).post(
            "/settle",
            json={
                "scenario": "success",
                "payment_link_id": LINK_ID,
                "amount": 15000,
            },
        )
    finally:
        app.dependency_overrides.clear()
        get_settings.cache_clear()

    assert response.status_code == 200
    body = response.json()
    delivery = body["deliveries"][0]
    assert body == {
        "scenario": "success",
        "deliveries": [
            {
                "event_id": f"evt_success_{LINK_ID}",
                "http_status": 200,
                "response_body": {
                    "event_id": f"evt_success_{LINK_ID}",
                    "outcome": "applied",
                    "duplicate": False,
                },
            }
        ],
    }
    assert "response_text" not in delivery
