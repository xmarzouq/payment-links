import hashlib
import hmac

from app.utils.hmac import verify_webhook_signature


def sign(body: bytes) -> str:
    return hmac.new(b"dev-only-webhook-hmac", body, hashlib.sha256).hexdigest()


def test_verify_accepts_hmac_of_exact_bytes() -> None:
    body = b'{"event_id":"evt_1"}'
    signature = hmac.new(b"dev-only-webhook-hmac", body, hashlib.sha256).hexdigest()
    assert verify_webhook_signature(
        secret="dev-only-webhook-hmac",
        body=body,
        provided=signature,
    )


def test_verify_rejects_different_bytes() -> None:
    assert not verify_webhook_signature(
        secret="dev-only-webhook-hmac",
        body=b"{}",
        provided=sign(b"[]"),
    )


def test_verify_rejects_uppercase_and_missing() -> None:
    assert not verify_webhook_signature(secret="s" * 16, body=b"{}", provided=None)
    assert not verify_webhook_signature(secret="s" * 16, body=b"{}", provided="AA")
