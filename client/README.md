# Payment links API

FastAPI service in `client/` for merchants to create payment links, list and fetch them, cancel pending links, and accept signed provider webhooks. Postgres stores links and events; Redis counts per-merchant request rate. The provider stand-in lives in `server/` as a separate process. `docker-compose.yml` here does not start the simulator.

## Setup (terminal 1)

From a clean shell:

1. Install **Docker** and **Python 3.12** (Python is only required on the host if you run tests or extract JSON with `python -c`).
2. `cd client`
3. Copy env: `cp .env.example .env`

  | Variable                 | Purpose                                                                   |
  | ------------------------ | ------------------------------------------------------------------------- |
  | `APP_ENV`                | Environment label (`dev` locally)                                         |
  | `LOG_LEVEL`              | Log level for non-Compose runs                                            |
  | `DATABASE_DSN`           | Async Postgres URL (host runs/tests; Compose overrides inside containers) |
  | `REDIS_URL`              | Redis URL for rate-limit counter                                          |
  | `WEBHOOK_HMAC_SECRET`    | HMAC key for `POST /webhooks/provider` (must match `server/.env`)         |
  | `DEV_MERCHANT_A_API_KEY` | Plaintext key seeded for merchant A                                       |
  | `DEV_MERCHANT_B_API_KEY` | Plaintext key seeded for merchant B                                       |

   Compose also injects demo values: merchant A `dev-only-merchant-a-key`, merchant B `dev-only-merchant-b-key`, webhook secret `dev-only-webhook-hmac`.
4. Start stack: `docker compose up -d`
5. Wait for API health:
  ```bash
   curl -sS http://127.0.0.1:8000/health
  ```
   Expect HTTP **200** and body `{"status":"ok"}`.
6. If health is not **200**, inspect logs: `docker compose logs -f api` (and `migrate` if migrations failed).
7. Published ports: API `127.0.0.1:8000`, Postgres `127.0.0.1:5432`, Redis `127.0.0.1:6379`.
8. Named Docker volumes (not hash names): `payment_links_postgres_data`, `payment_links_redis_data`. List them with `docker volume ls | grep payment_links`. Wipe local data: `docker compose down -v` from `client/`.
9. The `migrate` service runs `alembic upgrade head` once per bring-up; the `api` container does **not** run migrations on startup.



## Simulator (terminal 2)

1. `cd server`
2. Python **3.12+** (see `server/pyproject.toml`): `python -m venv .venv`, then `source .venv/bin/activate`
3. `pip install -e '.[dev]'`
4. `cp .env.example .env`
5. These must match the API stack:
  - `API_WEBHOOK_URL=http://127.0.0.1:8000/webhooks/provider`
  - `WEBHOOK_HMAC_SECRET=dev-only-webhook-hmac`
6. Start: `python -m app` — binds `http://127.0.0.1:8001`



## Walkthrough

Use merchant A (`X-API-Key: dev-only-merchant-a-key`) unless a step says merchant B. References and idempotency keys below use the suffix `demo1`. If create returns **409** `reference_conflict`, change `demo1` to another suffix (for example `demo2`) in `reference` and `Idempotency-Key`.

### Health and ready

**Goal:** Liveness and dependency probes.

```bash
curl -sS http://127.0.0.1:8000/health
```

HTTP **200** — `status` is `ok`.

```bash
curl -sS http://127.0.0.1:8000/ready
```

HTTP **200** — `status` `ok`, `postgres` `up`, `redis` `up`.

### Create a valid link

**Goal:** First insert returns **201** and a pending link id.

```bash
curl -sS -o ./tmp/link-demo1.json \
  -X POST http://127.0.0.1:8000/payment-links \
  -H 'Content-Type: application/json' \
  -H 'X-API-Key: dev-only-merchant-a-key' \
  -H 'Idempotency-Key: idem-demo1-create' \
  -d '{"reference":"ref-demo1","amount":15000,"currency":"EGP","description":"water"}' | jq .
```

HTTP **201** — `status` `pending`. Save the link id:

```bash
LINK=$(python3 -c 'import json; print(json.load(open("./tmp/link-demo1.json"))["id"])')
```



### Missing `X-API-Key`

**Goal:** Unauthenticated create is rejected.

```bash
curl -sS -X POST http://127.0.0.1:8000/payment-links \
  -H 'Content-Type: application/json' \
  -H 'Idempotency-Key: idem-demo1-a1' \
  -d '{"reference":"ref-demo1-a1","amount":15000,"currency":"EGP","description":"water"}' | jq .
```

HTTP **401** — `detail.code` `missing_api_key`.

### Invalid API key

```bash
curl -sS -X POST http://127.0.0.1:8000/payment-links \
  -H 'Content-Type: application/json' \
  -H 'X-API-Key: not-a-real-key-value' \
  -H 'Idempotency-Key: idem-demo1-a2' \
  -d '{"reference":"ref-demo1-a2","amount":15000,"currency":"EGP","description":"water"}' | jq .
```

HTTP **401** — `detail.code` `invalid_api_key`.

### Create validation errors (422)

Each request uses a fresh `Idempotency-Key` and `reference`. Expect HTTP **422** (FastAPI validation `detail` list); no link row.

Amount zero:

```bash
curl -sS -X POST http://127.0.0.1:8000/payment-links \
  -H 'Content-Type: application/json' \
  -H 'X-API-Key: dev-only-merchant-a-key' \
  -H 'Idempotency-Key: idem-demo1-v0' \
  -d '{"reference":"ref-demo1-v0","amount":0,"currency":"EGP","description":"water"}' | jq .
```

Amount negative:

```bash
curl -sS -X POST http://127.0.0.1:8000/payment-links \
  -H 'Content-Type: application/json' \
  -H 'X-API-Key: dev-only-merchant-a-key' \
  -H 'Idempotency-Key: idem-demo1-vneg' \
  -d '{"reference":"ref-demo1-vneg","amount":-1,"currency":"EGP","description":"water"}' | jq .
```

Currency not `EGP`:

```bash
curl -sS -X POST http://127.0.0.1:8000/payment-links \
  -H 'Content-Type: application/json' \
  -H 'X-API-Key: dev-only-merchant-a-key' \
  -H 'Idempotency-Key: idem-demo1-vusd' \
  -d '{"reference":"ref-demo1-vusd","amount":15000,"currency":"USD","description":"water"}' | jq .
```

Lowercase `egp`:

```bash
curl -sS -X POST http://127.0.0.1:8000/payment-links \
  -H 'Content-Type: application/json' \
  -H 'X-API-Key: dev-only-merchant-a-key' \
  -H 'Idempotency-Key: idem-demo1-vegp' \
  -d '{"reference":"ref-demo1-vegp","amount":15000,"currency":"egp","description":"water"}' | jq .
```

Missing `reference`:

```bash
curl -sS -X POST http://127.0.0.1:8000/payment-links \
  -H 'Content-Type: application/json' \
  -H 'X-API-Key: dev-only-merchant-a-key' \
  -H 'Idempotency-Key: idem-demo1-vref' \
  -d '{"amount":15000,"currency":"EGP","description":"water"}' | jq
```

`reference` starting with `migref_`:

```bash
curl -sS -X POST http://127.0.0.1:8000/payment-links \
  -H 'Content-Type: application/json' \
  -H 'X-API-Key: dev-only-merchant-a-key' \
  -H 'Idempotency-Key: idem-demo1-vmig' \
  -d '{"reference":"migref_aa","amount":15000,"currency":"EGP","description":"water"}' | jq .
```

Missing `Idempotency-Key`:

```bash
curl -sS -X POST http://127.0.0.1:8000/payment-links \
  -H 'Content-Type: application/json' \
  -H 'X-API-Key: dev-only-merchant-a-key' \
  -d '{"reference":"ref-demo1-videm","amount":15000,"currency":"EGP","description":"water"}' | jq .
```



### Idempotent replay (same key, same body)

**Goal:** Retry returns the same link without a second insert.

```bash
curl -sS -X POST http://127.0.0.1:8000/payment-links \
  -H 'Content-Type: application/json' \
  -H 'X-API-Key: dev-only-merchant-a-key' \
  -H 'Idempotency-Key: idem-demo1-create' \
  -d '{"reference":"ref-demo1","amount":15000,"currency":"EGP","description":"water"}' | jq .
```

HTTP **200** — `id` matches `$LINK`. The server hashes a canonical JSON form of the create body (sorted keys, fixed separators, normalized `expires_at`). Same key plus same hash means the original request, not a new one.

### Idempotency conflict (same key, different body)

```bash
curl -sS -X POST http://127.0.0.1:8000/payment-links \
  -H 'Content-Type: application/json' \
  -H 'X-API-Key: dev-only-merchant-a-key' \
  -H 'Idempotency-Key: idem-demo1-create' \
  -d '{"reference":"ref-demo1","amount":15001,"currency":"EGP","description":"water"}' | jq .
```

HTTP **409** — `detail.code` `idempotency_conflict`. The stored row keeps `amount` **15000**. The idempotency key is already bound to the first payload hash; a different hash is a new request on a spent key.

### Get by id

```bash
curl -sS "http://127.0.0.1:8000/payment-links/$LINK" \
  -H 'X-API-Key: dev-only-merchant-a-key' | jq .
```

HTTP **200** — link JSON including `status` `pending`.

### Get with merchant B

```bash
curl -sS "http://127.0.0.1:8000/payment-links/$LINK" \
  -H 'X-API-Key: dev-only-merchant-b-key' | jq .
```

HTTP **404** — `detail.code` `not_found`.

### List links

```bash
curl -sS 'http://127.0.0.1:8000/payment-links?limit=10' \
  -H 'X-API-Key: dev-only-merchant-a-key' | jq .
```

HTTP **200** — `items`, `next_cursor`, `has_more`.

### List `status=pending`

```bash
curl -sS 'http://127.0.0.1:8000/payment-links?limit=10&status=pending' \
  -H 'X-API-Key: dev-only-merchant-a-key' | jq .
```

HTTP **200** — `items` only include pending links (includes `$LINK`).

### List invalid status

```bash
curl -sS 'http://127.0.0.1:8000/payment-links?status=nope' \
  -H 'X-API-Key: dev-only-merchant-a-key' | jq .
```

HTTP **422** — validation error.

### List invalid `limit`

```bash
curl -sS 'http://127.0.0.1:8000/payment-links?limit=0' \
  -H 'X-API-Key: dev-only-merchant-a-key' | jq .
```

```bash
curl -sS 'http://127.0.0.1:8000/payment-links?limit=101' \
  -H 'X-API-Key: dev-only-merchant-a-key' | jq .
```

Both HTTP **422**.

### Cancel pending link

```bash
curl -sS -X POST "http://127.0.0.1:8000/payment-links/$LINK/cancel" \
  -H 'X-API-Key: dev-only-merchant-a-key' | jq .
```

HTTP **200** — `status` `cancelled`.

### Cancel again

```bash
curl -sS -X POST "http://127.0.0.1:8000/payment-links/$LINK/cancel" \
  -H 'X-API-Key: dev-only-merchant-a-key' | jq .
```

HTTP **409** — `detail.code` `not_cancellable`, `detail.status` `cancelled`.

### Cancel with merchant B

```bash
curl -sS -X POST "http://127.0.0.1:8000/payment-links/$LINK/cancel" \
  -H 'X-API-Key: dev-only-merchant-b-key' | jq .
```

HTTP **404** — `detail.code` `not_found`.

### Cancel a paid link

**Goal:** Terminal `paid` cannot be cancelled.

Create a second link:

```bash
curl -sS -o ./tmp/link-demo1-paid.json \
  -X POST http://127.0.0.1:8000/payment-links \
  -H 'Content-Type: application/json' \
  -H 'X-API-Key: dev-only-merchant-a-key' \
  -H 'Idempotency-Key: idem-demo1-paid' \
  -d '{"reference":"ref-demo1-paid","amount":15000,"currency":"EGP","description":"water"}'
```

HTTP **201**. Then:

```bash
LINK_PAID=$(python3 -c 'import json; print(json.load(open("./tmp/link-demo1-paid.json"))["id"])')
curl -sS -X POST http://127.0.0.1:8001/settle \
  -H 'Content-Type: application/json' \
  -d "{\"scenario\":\"success\",\"payment_link_id\":\"$LINK_PAID\",\"amount\":15000}" | jq .
```

Simulator HTTP **200**; `deliveries[0].http_status` **200**, `deliveries[0].response_body.outcome` `applied`. Cancel:

```bash
curl -sS -X POST "http://127.0.0.1:8000/payment-links/$LINK_PAID/cancel" \
  -H 'X-API-Key: dev-only-merchant-a-key' | jq .
```

HTTP **409** — `detail.code` `not_cancellable`, `detail.status` `paid`.

### Success scenario → paid

Create a third link:

```bash
curl -sS -o ./tmp/link-demo1-success.json \
  -X POST http://127.0.0.1:8000/payment-links \
  -H 'Content-Type: application/json' \
  -H 'X-API-Key: dev-only-merchant-a-key' \
  -H 'Idempotency-Key: idem-demo1-success' \
  -d '{"reference":"ref-demo1-success","amount":15000,"currency":"EGP","description":"water"}' 
```

HTTP **201**. Settle and verify:

```bash
LINK_SUCCESS=$(python3 -c 'import json; print(json.load(open("./tmp/link-demo1-success.json"))["id"])')
curl -sS -X POST http://127.0.0.1:8001/settle \
  -H 'Content-Type: application/json' \
  -d "{\"scenario\":\"success\",\"payment_link_id\":\"$LINK_SUCCESS\",\"amount\":15000}"
curl -sS "http://127.0.0.1:8000/payment-links/$LINK_SUCCESS" \
  -H 'X-API-Key: dev-only-merchant-a-key' | jq .
```

Settle: simulator **200**, downstream **200**, `outcome` `applied`. GET: **200**, `status` `paid`.

### Replay scenario

New pending link:

```bash
curl -sS -o ./tmp/link-demo1-replay.json \
  -X POST http://127.0.0.1:8000/payment-links \
  -H 'Content-Type: application/json' \
  -H 'X-API-Key: dev-only-merchant-a-key' \
  -H 'Idempotency-Key: idem-demo1-replay' \
  -d '{"reference":"ref-demo1-replay","amount":15000,"currency":"EGP","description":"water"}' 
```

```bash
LINK_REPLAY=$(python3 -c 'import json; print(json.load(open("/tmp/link-demo1-replay.json"))["id"])')
curl -sS -X POST http://127.0.0.1:8001/settle \
  -H 'Content-Type: application/json' \
  -d "{\"scenario\":\"replay\",\"payment_link_id\":\"$LINK_REPLAY\",\"amount\":15000}" | jq .
```

Simulator **200** — two `deliveries`; both `http_status` **200**; second `response_body.duplicate` **true**. Link ends `paid` with one provider event effect.

### Failure scenario

```bash
curl -sS -o ./tmp/link-demo1-fail.json \
  -X POST http://127.0.0.1:8000/payment-links \
  -H 'Content-Type: application/json' \
  -H 'X-API-Key: dev-only-merchant-a-key' \
  -H 'Idempotency-Key: idem-demo1-fail' \
  -d '{"reference":"ref-demo1-fail","amount":15000,"currency":"EGP","description":"water"}'
```

```bash
LINK_FAIL=$(python3 -c 'import json; print(json.load(open("./tmp/link-demo1-fail.json"))["id"])')
curl -sS -X POST http://127.0.0.1:8001/settle \
  -H 'Content-Type: application/json' \
  -d "{\"scenario\":\"failure\",\"payment_link_id\":\"$LINK_FAIL\",\"amount\":15000}"
curl -sS "http://127.0.0.1:8000/payment-links/$LINK_FAIL" \
  -H 'X-API-Key: dev-only-merchant-a-key' | jq .
```

Downstream **200**, `outcome` `applied`. GET: **200**, `status` `failed`.

### Amount mismatch

```bash
curl -sS -o ./tmp/link-demo1-mismatch.json \
  -X POST http://127.0.0.1:8000/payment-links \
  -H 'Content-Type: application/json' \
  -H 'X-API-Key: dev-only-merchant-a-key' \
  -H 'Idempotency-Key: idem-demo1-mismatch' \
  -d '{"reference":"ref-demo1-mismatch","amount":15000,"currency":"EGP","description":"water"}'
```

```bash
LINK_MISMATCH=$(python3 -c 'import json; print(json.load(open("./tmp/link-demo1-mismatch.json"))["id"])')
curl -sS -X POST http://127.0.0.1:8001/settle \
  -H 'Content-Type: application/json' \
  -d "{\"scenario\":\"amount_mismatch\",\"payment_link_id\":\"$LINK_MISMATCH\",\"amount\":15000}"
curl -sS "http://127.0.0.1:8000/payment-links/$LINK_MISMATCH" \
  -H 'X-API-Key: dev-only-merchant-a-key' | jq .
```

Downstream **200**, `outcome` `amount_mismatch` (simulator sends amount **15001**). GET: **200**, `status` still `pending`.

### Bad signature

```bash
curl -sS -o ./tmp/link-demo1-badsig.json \
  -X POST http://127.0.0.1:8000/payment-links \
  -H 'Content-Type: application/json' \
  -H 'X-API-Key: dev-only-merchant-a-key' \
  -H 'Idempotency-Key: idem-demo1-badsig' \
  -d '{"reference":"ref-demo1-badsig","amount":15000,"currency":"EGP","description":"water"}'
```

```bash
LINK_BADSIG=$(python3 -c 'import json; print(json.load(open("./tmp/link-demo1-badsig.json"))["id"])')
curl -sS -X POST http://127.0.0.1:8001/settle \
  -H 'Content-Type: application/json' \
  -d "{\"scenario\":\"bad_signature\",\"payment_link_id\":\"$LINK_BADSIG\",\"amount\":15000}" | jq .
```

Simulator **200**; `deliveries[0].http_status` **401**. Link stays `pending`.

### Success after cancel (`ignored_terminal`)

```bash
curl -sS -o ./tmp/link-demo1-term.json \
  -X POST http://127.0.0.1:8000/payment-links \
  -H 'Content-Type: application/json' \
  -H 'X-API-Key: dev-only-merchant-a-key' \
  -H 'Idempotency-Key: idem-demo1-term' \
  -d '{"reference":"ref-demo1-term","amount":15000,"currency":"EGP","description":"water"}'
```

```bash
LINK_TERM=$(python3 -c 'import json; print(json.load(open("./tmp/link-demo1-term.json"))["id"])')
curl -sS -X POST "http://127.0.0.1:8000/payment-links/$LINK_TERM/cancel" \
  -H 'X-API-Key: dev-only-merchant-a-key'
curl -sS -X POST http://127.0.0.1:8001/settle \
  -H 'Content-Type: application/json' \
  -d "{\"scenario\":\"success\",\"payment_link_id\":\"$LINK_TERM\",\"amount\":15000}"
curl -sS "http://127.0.0.1:8000/payment-links/$LINK_TERM" \
  -H 'X-API-Key: dev-only-merchant-a-key'
```

Cancel: **200**, `status` `cancelled`. Settle: downstream **200**, `outcome` `ignored_terminal`. GET: **200**, `status` remains `cancelled`.

### Sequence: failure then success → paid

```bash
curl -sS -o ./tmp/link-demo1-seq.json \
  -X POST http://127.0.0.1:8000/payment-links \
  -H 'Content-Type: application/json' \
  -H 'X-API-Key: dev-only-merchant-a-key' \
  -H 'Idempotency-Key: idem-demo1-seq' \
  -d '{"reference":"ref-demo1-seq","amount":15000,"currency":"EGP","description":"water"}'
```

```bash
LINK_SEQ=$(python3 -c 'import json; print(json.load(open("./tmp/link-demo1-seq.json"))["id"])')
curl -sS -X POST http://127.0.0.1:8001/settle \
  -H 'Content-Type: application/json' \
  -d "{\"scenario\":\"sequence\",\"sequence\":[\"failure\",\"success\"],\"payment_link_id\":\"$LINK_SEQ\",\"amount\":15000}"
curl -sS "http://127.0.0.1:8000/payment-links/$LINK_SEQ" \
  -H 'X-API-Key: dev-only-merchant-a-key' | jq .
```

Simulator **200** — two deliveries; first `outcome` `applied` with `status` `failed`, second `outcome` `applied`. GET: **200**, `status` `paid`.

## Design



### Link status and webhooks

- `cancelled` and `expired` are terminal for webhooks: events may be stored but status does not change.
- `paid` never regresses.
- `failed` may become `paid` on `payment.succeeded`.
- Lazy expiry runs on cancel and webhook paths, not on GET or list.
- Every merchant route scopes data by API key; another merchant’s id returns **404** `not_found`, not 403.
- Webhook replay uses SHA-256 of raw body bytes (same `event_id`, same bytes → **200** `duplicate` true; different bytes → **409** `payload_mismatch`).



### Migrations 0001–0005

Hand-written Alembic chain: schema and tables (**0001**), nullable `reference` (**0002**), concurrent unique index on `(merchant_id, reference)` (**0003**), backfill (**0004**), `NOT NULL` on `reference` (**0005**). **Deploy gate:** after **0002** and **0003**, deploy the app build that sends `reference` on every create; then run **0004** and **0005**. One migrate job per step; API replicas must not each run Alembic. Local Compose runs `upgrade head` once before `api` starts.

### Rate limit and Redis

- Merchant routes (`/payment-links` …): **60** requests per **60** seconds per merchant via Redis; over limit → **429** `rate_limited` with `Retry-After`.
- `POST /webhooks/provider` does not use Redis.
- If Redis is unavailable, merchant routes return **503** `redis_unavailable`; invalid or missing API keys still return **401** without Redis.



## Tests

With Postgres and Redis from Compose, from `client/`:

```bash
pytest
```

Optional: `TEST_DATABASE_DSN`, `TEST_REDIS_URL` (see `tests/` defaults).