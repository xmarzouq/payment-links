import hashlib
import json
from datetime import UTC

from app.schemas.payment_link import PaymentLinkCreate


def canonical_create_sha256(body: PaymentLinkCreate) -> str:
    expires = None
    if body.expires_at is not None:
        expires = body.expires_at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    payload = {
        "amount": body.amount,
        "currency": body.currency,
        "description": body.description,
        "expires_at": expires,
        "reference": body.reference,
    }
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()
    return hashlib.sha256(raw).hexdigest()
