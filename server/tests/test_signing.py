import hashlib
import hmac
import json
from collections.abc import Iterator

import httpx
import pytest
from pydantic import ValidationError

from app.config import get_settings
from app.scenarios import SettleRequest, settle_link
from app.signing import sign_body
from tests.support import LINK_ID, SECRET, WEBHOOK_URL, RecordingClient, applied


def _request(scenario: str, **overrides: object) -> SettleRequest:
    payload: dict[str, object] = {
        "scenario": scenario,
        "payment_link_id": LINK_ID,
        "amount": 15000,
    }
    payload.update(overrides)
    return SettleRequest.model_validate(payload)


@pytest.fixture
def isolated_env(monkeypatch: pytest.MonkeyPatch, tmp_path: object) -> Iterator[None]:
    monkeypatch.chdir(tmp_path)
    for name in ("API_WEBHOOK_URL", "WEBHOOK_HMAC_SECRET", "HOST", "PORT"):
        monkeypatch.delenv(name, raising=False)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


async def test_success_signs_the_bytes_it_sends(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    signed: list[bytes] = []
    real_sign = sign_body

    def spy(secret: str, body: bytes) -> str:
        signed.append(body)
        return real_sign(secret, body)

    monkeypatch.setattr("app.scenarios.sign_body", spy)
    client = RecordingClient(applied)
    await settle_link(
        _request("success"),
        client=client,
        url=WEBHOOK_URL,
        secret=SECRET,
    )

    request = client.requests[0]
    posted = client.calls[0]
    expected = hmac.new(SECRET.encode(), request.content, hashlib.sha256).hexdigest()
    assert hmac.compare_digest(expected, request.headers["x-signature"])
    assert json.loads(request.content)["type"] == "payment.succeeded"
    assert posted["content"] is signed[0]
    assert request.content == signed[0]
    assert posted["url"] == WEBHOOK_URL
    assert "json" not in posted
    assert posted["headers"] == {
        "X-Signature": expected,
        "Content-Type": "application/json",
    }
    canonical = json.dumps(
        json.loads(request.content),
        separators=(",", ":"),
        sort_keys=True,
    ).encode()
    assert request.content == canonical


async def test_bad_signature_does_not_match_the_real_secret() -> None:
    client = RecordingClient(applied)
    await settle_link(
        _request("bad_signature"),
        client=client,
        url=WEBHOOK_URL,
        secret=SECRET,
    )

    request = client.requests[0]
    bad = hmac.new(
        f"{SECRET}.bad".encode(),
        request.content,
        hashlib.sha256,
    ).hexdigest()
    real = hmac.new(SECRET.encode(), request.content, hashlib.sha256).hexdigest()
    provided = request.headers["x-signature"]
    assert hmac.compare_digest(bad, provided)
    assert not hmac.compare_digest(real, provided)
    payload = json.loads(request.content)
    assert payload["type"] == "payment.succeeded"
    assert payload["event_id"] == f"evt_badsig_{LINK_ID}"
    assert payload["amount"] == 15000


async def test_replay_posts_identical_bytes_twice() -> None:
    phases: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        phases.append("start")
        if phases.count("start") > phases.count("end") + 1:
            raise AssertionError("second post started before the first returned")
        phases.append("end")
        duplicate = phases.count("end") == 2
        return applied(request, duplicate=duplicate)

    client = RecordingClient(handler)
    result = await settle_link(
        _request("replay"),
        client=client,
        url=WEBHOOK_URL,
        secret=SECRET,
    )

    assert len(client.requests) == 2
    assert client.requests[0].content == client.requests[1].content
    assert client.calls[0]["content"] is client.calls[1]["content"]
    first = json.loads(client.requests[0].content)
    second = json.loads(client.requests[1].content)
    assert first["event_id"] == second["event_id"] == f"evt_success_{LINK_ID}"
    assert result.deliveries[0].http_status == 200
    assert result.deliveries[1].http_status == 200
    assert result.deliveries[1].response_body == {
        "event_id": f"evt_success_{LINK_ID}",
        "outcome": "applied",
        "duplicate": True,
    }


async def test_replay_uses_caller_supplied_event_id() -> None:
    client = RecordingClient(applied)
    await settle_link(
        _request("replay", event_id="evt_caller_replay"),
        client=client,
        url=WEBHOOK_URL,
        secret=SECRET,
    )

    assert len(client.requests) == 2
    assert client.requests[0].content == client.requests[1].content
    payload = json.loads(client.requests[0].content)
    assert payload["event_id"] == "evt_caller_replay"
    assert payload["type"] == "payment.succeeded"


@pytest.mark.parametrize("host", ["0.0.0.0", "localhost"])
def test_host_rejects_non_loopback(
    isolated_env: None,
    monkeypatch: pytest.MonkeyPatch,
    host: str,
) -> None:
    monkeypatch.setenv("API_WEBHOOK_URL", WEBHOOK_URL)
    monkeypatch.setenv("WEBHOOK_HMAC_SECRET", SECRET)
    monkeypatch.setenv("HOST", host)
    with pytest.raises(ValidationError):
        get_settings()


def test_default_bind_is_loopback(
    isolated_env: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("API_WEBHOOK_URL", WEBHOOK_URL)
    monkeypatch.setenv("WEBHOOK_HMAC_SECRET", SECRET)
    settings = get_settings()
    assert settings.host == "127.0.0.1"
    assert settings.port == 8001


def test_secret_and_webhook_url_have_no_default(
    isolated_env: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("API_WEBHOOK_URL", WEBHOOK_URL)
    with pytest.raises(ValidationError):
        get_settings()
    get_settings.cache_clear()
    monkeypatch.setenv("WEBHOOK_HMAC_SECRET", SECRET)
    monkeypatch.delenv("API_WEBHOOK_URL")
    with pytest.raises(ValidationError):
        get_settings()


def test_runner_binds_settings_host(
    isolated_env: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("API_WEBHOOK_URL", WEBHOOK_URL)
    monkeypatch.setenv("WEBHOOK_HMAC_SECRET", SECRET)
    captured: dict[str, object] = {}

    def fake_run(target: str, *, host: str, port: int) -> None:
        captured["target"] = target
        captured["host"] = host
        captured["port"] = port

    import app.__main__ as runner

    monkeypatch.setattr(runner.uvicorn, "run", fake_run)
    runner.main()
    assert captured == {
        "target": "app.main:app",
        "host": "127.0.0.1",
        "port": 8001,
    }
