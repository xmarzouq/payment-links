import hashlib
import hmac


def verify_webhook_signature(*, secret: str, body: bytes, provided: str | None) -> bool:
    if provided is None or len(provided) != 64:
        return False
    if any(char not in "0123456789abcdef" for char in provided):
        return False
    expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, provided)
