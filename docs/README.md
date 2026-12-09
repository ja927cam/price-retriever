# Documentation

Start here, then jump to whichever page matches what you are doing.

| Page | Read it when |
|---|---|
| [Architecture](architecture.md) | You want to know how a request actually flows and why it is split between browser and model |
| [Using the service](usage.md) | You are deploying it and calling it for the first time |
| [API reference](api.md) | You need exact request/response shapes, status codes and field meanings |
| [Pricing and offers](pricing-and-offers.md) | You need to represent Clubcard/Nectar prices, multi-buys, or per-unit costs correctly |
| [Deployment](deployment.md) | You are building the image, running compose, or handling credentials |
| [Models](models.md) | You are choosing a model, or wondering what a run costs in tokens |
| [Development](development.md) | You are changing code, adding a retailer, or running the benchmark |
| [Troubleshooting](troubleshooting.md) | Something returned `success:false`, `degraded`, or a wrong price |
| [Watchlist, digests and UI](watchlist.md) | You want alerts when prices drop, or to manage watches |
| [Security](security.md) | You are exposing this beyond localhost, or reviewing SSRF/prompt-injection posture |
| [Verification](verification.md) | You want the evidence: what was tested, what broke, what remains unverified |

## One-paragraph summary

A stateless HTTP service that answers "what does this product cost at this retailer right
now?". Playwright/Chromium fetches and renders the retailer page; OpenCode (any capable model)
reads the captured page content and reports the price, offer and match confidence as JSON.
One container, no database, no cache, no scheduler. Callers own persistence and scheduling.

## The five-minute version

```bash
docker compose up -d --build
curl -X POST http://localhost:8000/auth/keys -H 'Content-Type: application/json' \
  -d '{"integration":"opencode-go","key":"oc_sk_..."}'
curl -X POST http://localhost:8000/price -H 'Content-Type: application/json' \
  -d '{"store":"asda","product":"Heinz Baked Beans 4 x 415g"}'
```

`price` is the shelf price. `pricing.loyalty_price` is the card price. `offer` describes a
promotion, or is `null`. `success:false` is a legitimate answer, not an outage.
