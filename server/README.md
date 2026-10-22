# Provider simulator

Standalone process that replaces the payment provider in the local demo. It builds a JSON webhook body, signs the **raw body bytes** with HMAC-SHA256, and POSTs to the API webhook URL. It returns downstream HTTP status and parsed JSON. It has **no database** and does **not** import `client/`.

`client/docker-compose.yml` does **not** start this service.

## Setup

1. `cd server`
2. Python **3.12+** (`requires-python` in `pyproject.toml`). On macOS, `/usr/local/bin/python3` (3.13) is fine.
3. Create a fresh venv with that interpreter (not a broken `uv` copy):

   ```bash
   rm -rf .venv
   /usr/local/bin/python3 -m venv .venv
   source .venv/bin/activate
   pip install -e '.[dev]'
   ```

   If `python -m app` fails with `No module named 'encodings'` and paths under `/install`, your `.venv/bin/python` symlink is wrong. Delete `.venv` and run the block above.

4. `cp .env.example .env`

## Required environment (local)


| Variable              | Local value                               | Notes                                                                                     |
| --------------------- | ----------------------------------------- | ----------------------------------------------------------------------------------------- |
| `API_WEBHOOK_URL`     | `http://127.0.0.1:8000/webhooks/provider` | Published API on the host (not the Compose service name `api`)                            |
| `WEBHOOK_HMAC_SECRET` | `dev-only-webhook-hmac`                   | Must equal `WEBHOOK_HMAC_SECRET` in `client/docker-compose.yml` and `client/.env.example` |


Optional (defaults in code): `HOST=127.0.0.1` (only loopback allowed), `PORT=8001`.

## Start

```bash
python -m app
```

Listens on `http://127.0.0.1:8001`.

Health check:

```bash
curl -sS http://127.0.0.1:8001/health
```

HTTP **200** — `{"status":"ok"}`.

## `POST /settle` body schema

JSON object (strict). Required fields:


| Field             | Type    | Notes                                                                                                                 |
| ----------------- | ------- | --------------------------------------------------------------------------------------------------------------------- |
| `scenario`        | string  | One of the scenarios below                                                                                            |
| `payment_link_id` | string  | UUID string from `POST /payment-links` (**201** response `id`)                                                        |
| `amount`          | integer | Must be `> 0`; must match the link amount for a successful apply (except `amount_mismatch`, which sends `amount + 1`) |


Optional:


| Field         | Type     | Notes                                                                           |
| ------------- | -------- | ------------------------------------------------------------------------------- |
| `event_id`    | string   | Overrides auto-generated event ids for single-delivery scenarios                |
| `occurred_at` | datetime | ISO-8601 with timezone; default `2026-10-20T10:15:00Z`                          |
| `sequence`    | array    | Required when `scenario` is `sequence`; each step is `"success"` or `"failure"` |


Set `PAYMENT_LINK_ID` from a create response before running the curls below.

## Scenarios (full curls)

Simulator HTTP status is **200** on success unless validation fails (**422**). Downstream status is in `deliveries[].http_status`; API fields are in `deliveries[].response_body`.

### `success`

Posts one signed `payment.succeeded` with the given `amount`.

```bash
curl -sS -X POST http://127.0.0.1:8001/settle \
  -H 'Content-Type: application/json' \
  -d '{"scenario":"success","payment_link_id":"PAYMENT_LINK_ID","amount":15000}'
```

Optional explicit event id:

```bash
curl -sS -X POST http://127.0.0.1:8001/settle \
  -H 'Content-Type: application/json' \
  -d '{"scenario":"success","payment_link_id":"PAYMENT_LINK_ID","amount":15000,"event_id":"evt_custom_1"}'
```

Expect `deliveries[0].http_status` **200**, `response_body.outcome` `applied`, `response_body.duplicate` false.

### `failure`

Posts one signed `payment.failed`.

```bash
curl -sS -X POST http://127.0.0.1:8001/settle \
  -H 'Content-Type: application/json' \
  -d '{"scenario":"failure","payment_link_id":"PAYMENT_LINK_ID","amount":15000}'
```

Expect downstream **200**, `outcome` `applied`; link `status` becomes `failed`.

### `amount_mismatch`

Posts `payment.succeeded` with **amount + 1** (link amount unchanged in request).

```bash
curl -sS -X POST http://127.0.0.1:8001/settle \
  -H 'Content-Type: application/json' \
  -d '{"scenario":"amount_mismatch","payment_link_id":"PAYMENT_LINK_ID","amount":15000}'
```

Expect downstream **200**, `outcome` `amount_mismatch`; link stays `pending`.

If `amount` is **2147483647** or greater, the simulator returns HTTP **422** and does not POST.

### `bad_signature`

Same body as success but HMAC uses a wrong secret suffix.

```bash
curl -sS -X POST http://127.0.0.1:8001/settle \
  -H 'Content-Type: application/json' \
  -d '{"scenario":"bad_signature","payment_link_id":"PAYMENT_LINK_ID","amount":15000}'
```

Expect `deliveries[0].http_status` **401** (`detail.code` `invalid_signature` on the API).

### `replay`

Posts the **same signed body twice** (same `event_id` and bytes).

```bash
curl -sS -X POST http://127.0.0.1:8001/settle \
  -H 'Content-Type: application/json' \
  -d '{"scenario":"replay","payment_link_id":"PAYMENT_LINK_ID","amount":15000}'
```

Expect two deliveries; both downstream **200**; second `response_body.duplicate` **true**; one stored provider event.

### `sequence`

Posts multiple events in order. `sequence` is required; `event_id` on the request is ignored (per-step ids are generated).

Failure then success (link ends paid):

```bash
curl -sS -X POST http://127.0.0.1:8001/settle \
  -H 'Content-Type: application/json' \
  -d '{"scenario":"sequence","sequence":["failure","success"],"payment_link_id":"PAYMENT_LINK_ID","amount":15000}'
```

Expect two deliveries, both downstream **200**, both `outcome` `applied`; final link `status` `paid`.

## Response shape

Top level:

```json
{"scenario": "<name>", "deliveries": [ ... ]}
```

Each delivery:


| Field           | Meaning                                                                                        |
| --------------- | ---------------------------------------------------------------------------------------------- |
| `event_id`      | Event id sent in the webhook JSON                                                              |
| `http_status`   | HTTP status from `API_WEBHOOK_URL`                                                             |
| `response_body` | Parsed API JSON when valid JSON (includes `event_id`, `outcome`, `duplicate` on success paths) |
| `response_text` | Present only when the body is not JSON                                                         |


`outcome` values from the API include `applied`, `ignored_terminal`, `amount_mismatch`, `unknown_link`.

## What this process does not do

- No direct Postgres or Redis access; no link rows updated except via the API webhook.
- No unsigned webhook POSTs (except `bad_signature`, which deliberately uses a bad MAC).
- Not started by `client/docker-compose.yml`; run it manually in a second terminal while the API stack is up.



## Tests

From `server/`:

```bash
pytest
```

Tests use a mock HTTP transport; they do not need Postgres.