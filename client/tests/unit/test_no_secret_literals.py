from pathlib import Path


def test_app_source_has_no_dev_key_literals():
    text = "\n".join(path.read_text() for path in Path("app").rglob("*.py"))
    assert "dev-only-merchant-a-key" not in text
    assert "dev-only-merchant-b-key" not in text
    assert "dev-only-webhook-hmac" not in text
