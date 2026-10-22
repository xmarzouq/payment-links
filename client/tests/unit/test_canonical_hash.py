from datetime import UTC, datetime, timedelta, timezone

from app.schemas.payment_link import PaymentLinkCreate
from app.utils.hashing import canonical_create_sha256

_NULL_EXPIRES_DIGEST = (
    "35b89b9ae128f547025ef7c70d38074a30f76800cf9b9997dfd0f1ff8cdc1992"
)
_OFFSET_DIGEST = "0a368175b4856e11b633c1f6da0eda4e2b842f467a3170a0d2ace6bfb1465a1f"


def _body(**overrides: object) -> PaymentLinkCreate:
    payload: dict[str, object] = {
        "reference": "ref-create-1",
        "amount": 15000,
        "currency": "EGP",
        "description": "  spaced  ",
        "expires_at": None,
    }
    payload.update(overrides)
    return PaymentLinkCreate.model_validate(payload)


def test_canonical_hash_ignores_key_order() -> None:
    first = {
        "reference": "ref-create-1",
        "amount": 15000,
        "currency": "EGP",
        "description": "  spaced  ",
        "expires_at": None,
    }
    second = {
        "expires_at": None,
        "description": "  spaced  ",
        "currency": "EGP",
        "amount": 15000,
        "reference": "ref-create-1",
    }
    left = PaymentLinkCreate.model_validate(first)
    right = PaymentLinkCreate.model_validate(second)
    assert canonical_create_sha256(left) == canonical_create_sha256(right)
    assert canonical_create_sha256(left) == _NULL_EXPIRES_DIGEST


def test_canonical_hash_changes_when_amount_changes() -> None:
    one = _body(amount=15000)
    other = _body(amount=15001)
    assert canonical_create_sha256(one) != canonical_create_sha256(other)


def test_canonical_hash_normalizes_utc_offset() -> None:
    zulu = datetime(2026, 6, 1, 10, 0, tzinfo=UTC)
    plus_two = datetime(2026, 6, 1, 12, 0, tzinfo=timezone(timedelta(hours=2)))
    left = _body(expires_at=zulu)
    right = _body(expires_at=plus_two)
    assert canonical_create_sha256(left) == canonical_create_sha256(right)
    assert canonical_create_sha256(left) == _OFFSET_DIGEST
