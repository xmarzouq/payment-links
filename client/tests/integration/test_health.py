import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _compose(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["docker", "compose", *args],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
        timeout=60,
    )


def _wait_for_redis() -> None:
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        result = subprocess.run(
            ["docker", "compose", "exec", "-T", "redis", "redis-cli", "ping"],
            check=False,
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=10,
        )
        if result.returncode == 0 and "PONG" in result.stdout:
            return
        time.sleep(0.5)
    raise RuntimeError("Redis did not become ready")


async def test_health_ok(client):
    response = await client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


async def test_ready_reports_postgres_and_redis(client):
    response = await client.get("/ready")
    assert response.status_code == 200
    body = response.json()
    assert body["postgres"] == "up"
    assert body["redis"] == "up"
    assert body["status"] == "ok"


async def test_ready_degraded_when_redis_down(client):
    _compose("stop", "redis")
    try:
        health = await client.get("/health")
        assert health.status_code == 200
        assert health.json() == {"status": "ok"}
        response = await client.get("/ready")
        assert response.status_code == 200
        body = response.json()
        assert body["postgres"] == "up"
        assert body["redis"] == "down"
        assert body["status"] == "degraded"
    finally:
        _compose("up", "-d", "redis")
        _wait_for_redis()
