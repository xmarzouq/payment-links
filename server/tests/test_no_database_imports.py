from pathlib import Path


def test_server_source_does_not_touch_a_database() -> None:
    text = "\n".join(path.read_text() for path in Path("app").rglob("*.py"))
    for banned in ("sqlalchemy", "asyncpg", "alembic", "redis", "client.app"):
        assert banned not in text


def test_app_source_has_no_dev_secret_literal() -> None:
    text = "\n".join(path.read_text() for path in Path("app").rglob("*.py"))
    assert "dev-only-webhook-hmac" not in text
