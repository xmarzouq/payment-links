import json
from collections.abc import Awaitable, Callable
from typing import Any

import httpx

WEBHOOK_URL = "http://127.0.0.1:8000/webhooks/provider"
SECRET = "dev-only-webhook-hmac"
LINK_ID = "11111111-1111-4111-8111-111111111111"

Handler = Callable[[httpx.Request], httpx.Response | Awaitable[httpx.Response]]


class RecordingClient(httpx.AsyncClient):
    def __init__(self, handler: Handler) -> None:
        self.requests: list[httpx.Request] = []
        self.calls: list[dict[str, Any]] = []

        async def wrapped(request: httpx.Request) -> httpx.Response:
            self.requests.append(request)
            result = handler(request)
            if isinstance(result, Awaitable):
                return await result
            return result

        super().__init__(transport=httpx.MockTransport(wrapped))

    async def post(self, url: str, **kwargs: Any) -> httpx.Response:
        self.calls.append({"url": url, **kwargs})
        return await super().post(url, **kwargs)


def applied(request: httpx.Request, *, duplicate: bool = False) -> httpx.Response:
    payload = json.loads(request.content)
    return httpx.Response(
        200,
        json={
            "event_id": payload["event_id"],
            "outcome": "applied",
            "duplicate": duplicate,
        },
    )
