# Using the service

This is the practical guide: bring it up, call it, switch models, read the answers.

## 1. Start it

```bash
cd price-retriever
cp .env.example .env          # optional, defaults are sane
docker compose up -d --build
curl -s http://localhost:8000/health | jq
```

Expect:

```json
{"status":"ok","api":"ok","opencode":"opencode v2.5.0","browser":"ok","model":"opencode-go/deepseek-v4.1-flash"}
```

If `status` is `degraded`, the failing component is named in the payload — see
`docs/troubleshooting.md`.

## 2. Give it a provider key (first run only)

```bash
curl -X POST http://localhost:8000/auth/keys \
  -H 'Content-Type: application/json' \
  -d '{"integration":"opencode-go","key":"oc_sk_...","label":"OpenCode Go"}'
```

The key is stored in the mounted `opencode-config` volume, so it survives rebuilds. Or import
an export from a machine that is already logged in:

```bash
opencode auth export > creds.json
docker compose exec -T price-retriever opencode auth import < creds.json
```

## 3. Get one price

```bash
curl -s -X POST http://localhost:8000/price \
  -H 'Content-Type: application/json' \
  -d '{"store":"asda","product":"Heinz Baked Beans 4 x 415g"}' | jq
```

```json
{
  "success": true,
  "store": "asda",
  "price": 3.88,
  "currency": "GBP",
  "availability": "in_stock",
  "product_url": "https://www.asda.com/groceries/product/.../549486",
  "confidence": 0.96,
  "price_source": "search-tile",
  "error": null,
  "pricing": {"standard_price": 3.88, "loyalty_price": null, "loyalty_scheme": null, "per_unit_price": "£2.34/kg"},
  "offer": null
}
```

Read `price` for the simple case. Read `pricing` when loyalty cards matter. Read `offer` when
you want to show "any 2 for £3" or compute a basket cost.

## 4. Shop a product across all five

```bash
curl -s -X POST http://localhost:8000/prices \
  -H 'Content-Type: application/json' \
  -d '{
    "product": "Robinsons Apple & Blackcurrant 1.75L Double Concentrate No Added Sugar Squash 1.75L",
    "stores": ["amazon","asda","tesco","sainsburys","morrisons"]
  }' | jq '.results[] | {store, price, url: .product_url}, .summary'
```

Results come back one entry per store, in the order requested, plus a `summary` with the
cheapest store. One store failing does not fail the call.

## 5. Reuse a known product URL

Passing `url` skips the discovery step and usually halves latency:

```json
{"store":"tesco","product":"Robinsons Apple & Blackcurrant 1.75L","url":"https://www.tesco.com/shop/en-GB/products/268345446"}
```

If the URL is stale or shows the wrong product, the service falls back to searching — it is
an optimisation, not a contract.

## 6. Switch models without restarting

```bash
curl -s http://localhost:8000/models | jq -r '.models[] | "\(.provider)/\(.id)"' | sort | head -20

curl -s -X PUT http://localhost:8000/model \
  -H 'Content-Type: application/json' \
  -d '{"provider":"opencode","model":"deepseek-v4.1-flash-free"}' | jq
```

Subsequent requests use the new model. Requests already running keep the model they started
with, so a switch cannot corrupt an in-flight batch.

See `docs/models.md` for measured accuracy, latency and token cost per model before choosing.

## 7. Watch usage

```bash
curl -s http://localhost:8000/stats/summary | jq
curl -s 'http://localhost:8000/stats?days=7' | jq '.tokens'
```

This is OpenCode's own telemetry: sessions, prompts, token breakdown, cost, tool reliability.

## 8. Use it from Postman

The repo ships a v3 YAML collection in `postman/collections/` and an environment in
`postman/environments/`. If your Postman workspace is local, it picks them up; otherwise
import `postman_collection.v3.yaml`.

Select the `Price Retriever - Local` environment so `{{baseUrl}}` resolves — a "No
Environment" selector is the most common cause of `ECONNREFUSED` in Postman even when the
service is healthy.

## 9. Wire it into your app

The service is stateless, so your scheduler is just a loop.

```python
import httpx

async def check(product, store, url=None):
    async with httpx.AsyncClient(timeout=180) as client:
        r = await client.post("http://price-retriever:8000/price",
                              json={"store": store, "product": product, "url": url})
        r.raise_for_status()
        data = r.json()
    if not data["success"]:
        return None                      # record the miss; do not invent a price
    return {
        "price": data["pricing"]["standard_price"],
        "loyalty": data["pricing"]["loyalty_price"],
        "scheme": data["pricing"]["loyalty_scheme"],
        "offer": data["offer"],
        "url": data["product_url"],
        "confidence": data["confidence"],
    }
```

Notes for integrators:

- Timeouts: allow 60–180s per product. This is a browser plus a model, not a cache hit.
- Concurrency: the service caps itself at `MAX_CONCURRENCY`; do not fan out 100 requests and
  expect them all to run at once.
- Etiquette: one retrieval per product per check cycle. Do not poll in a tight loop.
- Persist `product_url` from a success and pass it next time.

## 10. Interpret the flags correctly

| Field | What to do with it |
|---|---|
| `success: false` | Normal outcome. Log the `error`, retry later, do not store a price |
| `confidence < 0.8` | Accept only if you can tolerate a probable match (e.g. a different pack) |
| `price_source: search-tile` | Price came from a listing tile; usually fine, occasionally a neighbouring variant |
| `loyalty_price` non-null | Show it as conditional (`with Clubcard`) — never as the shelf price |
| `availability: unknown` | Do not claim in-stock |
| `offer: null` | Absence of an offer, not absence of data |

## 11. Common questions

**Does it cache?** No. Every call fetches. Caching is the caller's job.

**Does it store history?** No. It returns one observation per call.

**Can I schedule checks?** In your app. This service has no scheduler by design.

**Can I add a retailer?** Yes — `docs/development.md`, three small edits.

**Why is a price sometimes missing for Tesco or Sainsbury's?** Those sites block datacentre
IPs with Akamai. The service tries the browser, then falls back to its own fetch path, and
reports honestly if both are refused. See `docs/troubleshooting.md`.

**Is a loyalty price the real price?** It is a real price for card holders. The response
never conflates the two; `pricing.standard_price` is what anyone pays.
