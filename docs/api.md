# API Reference

Base URL: `http://localhost:8000` (or whatever host/port you publish).

Interactive schema: `GET /docs` (Swagger UI) and `GET /openapi.json`.

Every response is JSON. Errors from validation use FastAPI's standard `422` shape; service
errors use `4xx`/`5xx` with `{"detail": "..."}`.

---

## POST /price

Retrieve the current price of one product at one retailer.

### Request

```json
{
  "store": "asda",
  "product": "Heinz Baked Beans 4 x 415g",
  "url": null
}
```

| Field | Type | Required | Notes |
|---|---|---|---|
| `store` | string | yes | One of `amazon`, `asda`, `tesco`, `sainsburys`, `morrisons` (case-insensitive) |
| `product` | string | yes | Human-readable product description; non-empty after trimming |
| `url` | string \| null | no | A previously discovered product URL. Used as a starting point only |

`url` is an optimisation, never a requirement. If it is stale, redirects somewhere
unsuitable, or shows a different product, retrieval falls back to searching the retailer.
The agent never searches a different retailer than the one requested.

### Response

```json
{
  "success": true,
  "store": "asda",
  "product": "Heinz Baked Beans 4 x 415g",
  "price": 3.88,
  "currency": "GBP",
  "availability": "in_stock",
  "product_url": "https://www.asda.com/groceries/product/...",
  "confidence": 0.96,
  "price_source": "search-tile",
  "error": null,
  "pricing": {
    "standard_price": 3.88,
    "loyalty_price": null,
    "loyalty_scheme": null,
    "per_unit_price": "£2.34/kg"
  },
  "buying_options": [
    {"method": "one_time_purchase", "price": 3.88, "unit": "£2.34/kg"}
  ],
  "offer": {
    "description": "Any 2 for £3",
    "type": "multibuy",
    "required_quantity": 2,
    "paid_quantity": 2,
    "free_quantity": 0,
    "bundle_price": 3.0,
    "effective_unit_price": 1.5,
    "loyalty_only": false
  }
}
```

Field notes:

- `failure_type` is `null` on success, otherwise a machine-readable reason (see table below).
- `price` equals `pricing.standard_price` and exists for backwards compatibility.
- `availability` is `in_stock`, `out_of_stock` or `unknown`. It is never invented.
- `confidence` is 0–1. Roughly: ≥0.9 exact match, 0.6–0.9 probable, 0 no match.
- `price_source` describes where the number came from: `json-ld`, `html`, `text`,
  `search-tile` (a listing tile), or a fallback-path value.
- `buying_options` lists every purchase method the item page offers, each with a price
  (`one_time_purchase`, `subscribe_and_save`, `amazon_fresh`, `other_seller`, `multibuy`).
  Empty list on failure. See `docs/pricing-and-offers.md`.
- `pricing` and `offer` are `null` on failure.

Failure is still HTTP 200 with a populated `error`, because "no price found" is a normal
business outcome, not a transport failure:

```json
{
  "success": false,
  "store": "asda",
  "product": "Nonexistent Thing 999g",
  "price": null,
  "currency": "GBP",
  "availability": "unknown",
  "product_url": null,
  "confidence": 0.0,
  "price_source": null,
  "error": "No listing on the page matches the requested 999g pack size.",
  "pricing": null,
  "offer": null
}
```

### failure_type values

| Value | Meaning | What a caller should do |
|---|---|---|
| `product_not_found` | The retailer does not stock this product | Mark as unavailable; stop retrying until stock changes |
| `size_mismatch` | Only a different pack size/variant was shown | Check the requested pack size, or accept a near match deliberately |
| `page_blocked` | Retailer refused automated access (CAPTCHA/WAF) | Retry later; consider a different egress |
| `page_not_product` | Landed on a homepage, category or empty search | Retry with a better product name or a known URL |
| `price_not_found` | Product present, no price visible | Retry later; price may be loading or hidden |
| `ambiguous` | Several plausible matches | Disambiguate by passing an exact `url` |
| `page_unreachable` | Navigation failed entirely | Retry; treat as transport failure |
| `rate_limited` | Local free-tier guard tripped, or the provider returned 429 | Wait for the hint in `error` (it gives seconds or a daily reset), then retry |
| `agent_error` | Model returned nothing usable or timed out | Retry; if persistent, switch model |

```json
{
  "success": false,
  "failure_type": "size_mismatch",
  "error": "Only a different pack size or variant was found. Search results list only the standard 4 x 415g pack.",
  "price": null
}
```

### Rate limiting behaviour

Two stages, both reported as `failure_type: "rate_limited"`:

1. **Local guard (no provider call).** `RATE_LIMIT_RPM` (15) and `RATE_LIMIT_RPD` (500) are
   checked before fetching, and one unit is consumed per model invocation — including
   fallback attempts, so retries cannot quietly overshoot the budget. The `error` says which
   limit was hit and when to retry, e.g. `retry in ~12s`.
2. **Provider 429.** If the provider still throttles, the CLI's error stream is inspected for
   `429` / `free-limit`; the service reports `rate_limited` and, if
   `OPENCODE_FALLBACK_MODELS` is set, retries the same already-fetched payload on the next
   model first.

429s are never surfaced as a generic `agent_error`, and a throttled request never returns a
fabricated price.

### Status codes

| Code | Meaning |
|---|---|
| 200 | Retrieved, or a well-formed "could not retrieve" result |
| 400 | URL blocked (localhost, private range, metadata address) |
| 422 | Invalid body: unknown store, empty product, bad URL scheme |

```bash
curl -X POST http://localhost:8000/price \
  -H 'Content-Type: application/json' \
  -d '{"store":"asda","product":"Heinz Baked Beans 4 x 415g"}'
```

---

## POST /prices — batch

Same product, several retailers, one call. Each store runs its own agent on its own browser
context, in parallel up to `MAX_CONCURRENCY`. The model is snapshotted once for the whole
batch.

### Request

```json
{
  "product": "Robinsons Apple & Blackcurrant 1.75L Double Concentrate No Added Sugar Squash 1.75L",
  "stores": ["amazon", "asda", "tesco", "sainsburys", "morrisons"],
  "urls": {
    "asda": "https://www.asda.com/groceries/product/...",
    "tesco": null
  }
}
```

| Field | Type | Required | Notes |
|---|---|---|---|
| `product` | string | yes | Shared across all stores |
| `stores` | string[] | yes | 1–5 unique supported identifiers; duplicates are collapsed |
| `urls` | object \| null | no | Optional map of store → candidate URL; missing keys are treated as `null` |

### Response

```json
{
  "product": "Robinsons Apple & Blackcurrant 1.75L Double Concentrate No Added Sugar Squash 1.75L",
  "results": [ { "store": "amazon", "...": "one PriceResponse per store, same order as request" } ],
  "summary": {
    "requested": 5,
    "succeeded": 5,
    "failed": 0,
    "cheapest_store": "amazon",
    "cheapest_price": 2.75
  }
}
```

`results[]` entries have exactly the `/price` response shape. A per-store failure does not
fail the batch; it appears as `success: false` in that entry. `summary` is a convenience —
`cheapest_*` only considers entries with a numeric price.

```bash
curl -X POST http://localhost:8000/prices \
  -H 'Content-Type: application/json' \
  -d '{"product":"Robinsons Apple & Blackcurrant 1.75L Double Concentrate No Added Sugar Squash 1.75L","stores":["amazon","asda","tesco","sainsburys","morrisons"]}'
```

Batch latency is roughly the slowest-store latency plus queueing, not the sum, because the
stores run concurrently (bounded by the semaphore).

---

## Model management

### GET /models

Models known to this OpenCode installation, from `opencode models`.

```json
{
  "models": [
    {"provider": "opencode", "id": "deepseek-v4.1-flash-free", "name": "deepseek-v4.1-flash-free"},
    {"provider": "opencode-go", "id": "deepseek-v4.1-flash", "name": "deepseek-v4.1-flash"}
  ]
}
```

`id` may include a `#variant` suffix; the full identifier to pass to `PUT /model` is
`provider/id`.

```bash
curl http://localhost:8000/models
```

### GET /model

The model that will actually be used by the next retrieval call.

```json
{
  "provider": "opencode-go",
  "model": "deepseek-v4.1-flash",
  "display_name": "deepseek-v4.1-flash",
  "full": "opencode-go/deepseek-v4.1-flash"
}
```

```bash
curl http://localhost:8000/model
```

### PUT /model

Change the active model. No restart, no config edit.

```json
{"provider": "opencode-go", "model": "deepseek-v4.1-flash"}
```

- The pair is validated against `opencode models` first; unknown models get `400`.
- The change is applied to a process-wide value under a lock.
- Every retrieval snapshots the model before starting, so in-flight requests keep the model
  they began with. A switch affects only subsequent requests.
- Selection is passed explicitly as `--model provider/model` on each invocation, rather than
  editing OpenCode's internal state.

```bash
curl -X PUT http://localhost:8000/model \
  -H 'Content-Type: application/json' \
  -d '{"provider":"opencode","model":"deepseek-v4.1-flash-free"}'
```

---

## Authentication helpers

These wrap `opencode auth` so keys can be managed without shelling into the container. No
endpoint ever returns a full secret.

### GET /auth

```json
{
  "credentials": [
    {"id": "cred_1e90...", "integrationID": "opencode-go", "label": "OpenCode Go", "active": true}
  ]
}
```

### GET /auth/export

Same list plus credential `value`, with the key masked to a prefix/suffix stub
(`oc_sk_...DHlU`).

### POST /auth/keys

Add a provider key by importing into OpenCode's credential store.

```json
{"integration": "opencode-go", "key": "oc_sk_...", "label": "OpenCode Go"}
```

Response: `{"success": true, "id": "cred_...", "message": "Key added"}`.

The key is written to OpenCode's store inside the container's mounted config volume. It is
never logged and never echoed back.

### DELETE /auth/{cred_id}

Remove a credential by id. Resolves the owning integration automatically before calling
`opencode auth logout`.

---

## Usage statistics

### GET /stats

Raw `opencode stats --json` — sessions, prompts, steps, token breakdown, cost, tool
reliability, activity.

Query parameters map to CLI flags: `days=int`, `all=true`, `models=true`, `full=true`.

```bash
curl 'http://localhost:8000/stats?days=7'
curl 'http://localhost:8000/stats?all=true'
```

### GET /stats/summary

Trimmed version for dashboards: `sessions`, `prompts`, `steps`, `tokens`, `cost`,
`tools.totals`, `activeDays`, `range`.

---

## GET /health

```json
{
  "status": "ok",
  "api": "ok",
  "opencode": "opencode v2.5.0",
  "browser": "ok",
  "model": "opencode-go/deepseek-v4.1-flash"
}
```

`status` is `ok` only when the API responds, the `opencode` binary answers `--version`, and
Chromium launches a context successfully. Otherwise it is `degraded` and the failing
component's message is included. Used by the container `HEALTHCHECK`.

Note that `/health` launching a browser costs a second or two; it is safe to poll every
30s but not in a tight loop.
