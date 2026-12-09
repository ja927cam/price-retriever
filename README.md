# Price Retriever

A stateless HTTP service that answers one question: **what does this product cost at this
retailer right now?**

Playwright/Chromium fetches and renders the retailer page. OpenCode (any capable model) reads
the captured page and reports the price, offer and match confidence as JSON. One container,
no database, no cache, no scheduler — your application owns persistence and scheduling.

Supported retailers: `amazon`, `asda`, `tesco`, `sainsburys`, `morrisons`.

```bash
docker compose up -d --build
curl -X POST http://localhost:8000/price \
  -H 'Content-Type: application/json' \
  -d '{"store":"asda","product":"Heinz Baked Beans 4 x 415g"}'
```

```json
{
  "success": true,
  "store": "asda",
  "price": 3.88,
  "availability": "in_stock",
  "product_url": "https://www.asda.com/groceries/product/.../549486",
  "confidence": 0.96,
  "pricing": {"standard_price": 3.88, "loyalty_price": null, "loyalty_scheme": null, "per_unit_price": "£2.34/kg"},
  "offer": null
}
```

## Why it is built this way

Scrapers break on layout changes. Handing a browser to an LLM burns tens of thousands of
tokens per lookup and behaves differently every run. This service splits the work:

- **Browser does the mechanical part** (render JS, clear cookie walls, pull the DOM, prices,
  JSON-LD, result tiles) — costs zero tokens.
- **Model does the judgement part** (is this the right pack size? is this a Clubcard price?)
  and gets a compact JSON payload instead of a live browser.

Result: ~5–11k input tokens per product-store instead of ~50k, deterministic fetching, and a
model contract you can test offline against fixtures.

## Runs without OpenCode Go

Defaults are free-tier only: `google/gemini-3.5-flash-lite`, fallback
`google/gemini-flash-lite-latest`, provider locked to `google`, and a local limiter at
15 requests/minute and 500/day. A Google AI Studio key is the only credential needed.

## Watchlist and price alerts

Watch products, set a target price, get one digest email a day listing everything at or below
target, and manage it all from `GET /ui`. Checks are spread to fit the provider's free budget,
and a per-page fingerprint cache means an unchanged page costs no tokens.

```bash
curl -X POST localhost:8000/watch -H 'Content-Type: application/json' \
  -d '{"product":"Heinz Baked Beans 4 x 415g","store":"amazon","target_price":3.20,"emails":["you@example.com"]}'
open http://localhost:8000/ui
```

See [docs/watchlist.md](docs/watchlist.md).

## Documentation

Full docs live in [`docs/`](docs/README.md):

- [Architecture](docs/architecture.md) — request flow, isolation, why the split exists
- [Using the service](docs/usage.md) — deploy, call, switch models, integrate
- [API reference](docs/api.md) — endpoints, shapes, status codes
- [Pricing and offers](docs/pricing-and-offers.md) — loyalty prices, multi-buys, per-unit
- [Deployment](docs/deployment.md) — container, compose, credentials
- [Models](docs/models.md) — measured accuracy, latency and token cost per model
- [Development](docs/development.md) — tests, adding a retailer, prompt changes, benchmark
- [Troubleshooting](docs/troubleshooting.md) — blocks, wrong pack sizes, timeouts
- [Security](docs/security.md) — SSRF, prompt injection, secret handling

## Endpoints

| Endpoint | Purpose |
|---|---|
| `POST /price` | One product, one retailer |
| `POST /prices` | One product, several retailers, in parallel |
| `GET /models` | Models available to this OpenCode install |
| `GET /model` | Active model |
| `PUT /model` | Switch model live, validated, no restart |
| `GET /auth` | Stored provider credentials (masked) |
| `POST /auth/keys` | Add a provider key |
| `DELETE /auth/{id}` | Remove a credential |
| `GET /stats`, `GET /stats/summary` | OpenCode usage telemetry |
| `GET /health` | API + CLI + browser status |

Interactive schema at `/docs`, raw at `/openapi.json`.

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `OPENCODE_MODEL` | `google/gemini-3.5-flash-lite` | Active model (Google AI Studio key required) |
| `OPENCODE_FALLBACK_MODELS` | `google/gemini-flash-lite-latest` | Tried when throttled or when the reader conservatively refuses |
| `OPENCODE_TIMEOUT` | `180` | Agent timeout, seconds |
| `BROWSER_TIMEOUT` | `30000` | Navigation timeout, ms |
| `MAX_CONCURRENCY` | `3` | Simultaneous retrievals |
| `MODEL_PROVIDERS` | `google` | Providers allowed as the active model (guards against spending Go) |
| `RATE_LIMIT_RPM` | `15` | Local guard for AI Studio's per-minute free limit |
| `RATE_LIMIT_RPD` | `500` | Local guard for AI Studio's per-day free limit |

## Project layout

```
app/
  main.py            FastAPI app, browser lifecycle
  api.py             routes
  schemas.py         request/response contracts
  config.py          env, retailers, thread-safe active model
  agent/
    runner.py        prompt, CLI invocation, parsing, validation
    runner_browser.py Playwright fetch + page feature extraction
    instructions.md  long-form brief for the browsing fallback path
  browser/
    chromium.py      browser lifecycle, stealth context, health
    inspection.py    page helpers
  retailers/         per-retailer domains, search URLs, hints
bench/               model benchmark harness + frozen fixtures
docs/                documentation
tests/               unit + browser tests (no live retailers, no paid calls)
postman/             v3 YAML collection + environment
```

## Honest limitations

- **Tesco and Sainsbury's may block a datacentre IP** with Akamai. The service detects the
  block and returns `failure_type: page_blocked` without calling a model. It does not attempt
  to defeat the protection.
- **ASDA product pages can trigger Cloudflare**; the service stays on the search page and
  reads result tiles instead, so the returned URL may be one it did not itself render.
- **`success: false` is a normal answer**, not an outage. Never fabricate a price to avoid it.
- **Docker build requires docker access** on the host; group membership is a one-time setup.

## Tests

```bash
pip install -r requirements.txt && pytest -v
```

Covers validation, SSRF guards, agent success/failure/malformed/timeout paths, model
management and real Chromium launch, with no network dependency.

## License / status

Internal project. Built as a single deployable component; see `docs/architecture.md` for the
boundaries that keep it that way.
