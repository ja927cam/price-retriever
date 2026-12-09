# Verification record

What has actually been executed, what the evidence was, and what remains unverified. Kept
honest deliberately: a claim without a command and an output is not a claim.

## Unit and integration tests

```bash
cd price-retriever
PYTHONPATH=. pytest tests -q
# 30 passed
```

Coverage:

| Area | Asserted |
|---|---|
| Request validation | Unknown store → 422; empty product → 422; non-http URL → 422 |
| SSRF | `localhost`, `127.0.0.1`, `169.254.169.254`, `10/8`, `192.168/16` all rejected |
| `/price` happy path | Mocked agent result maps correctly into `PriceResponse` |
| Agent failure | `success:false` with an error string, HTTP 200 |
| Malformed agent output | Error surface includes the raw reply; no exception |
| Timeout | Failure message names the timeout |
| Models | List, current model, valid switch, invalid switch → 400 |
| Auth | Credential listing shape |
| JSON extraction | Direct JSON, fenced block, embedded object, prose-wrapped |
| Result normalisation | String price coerced, failure fields nulled |
| Browser | Real Chromium launch, DOM read, screenshot file created |

Agent calls are mocked, so the suite spends no tokens and needs no retailer access.

## Live API verification (host, non-Docker)

```bash
curl -s localhost:8000/health
# {"status":"ok","api":"ok","opencode":"opencode v2.5.0","browser":"ok", ...}

curl -s localhost:8000/models | jq '.models | length'
# 40+

curl -s -X PUT localhost:8000/model -H 'Content-Type: application/json' \
  -d '{"provider":"opencode-go","model":"deepseek-v4.1-flash"}'
# 200, subsequent requests use it

curl -s localhost:8000/auth | jq
# credential ids + labels, no key material
```

## End-to-end retrieval, all five retailers

Single product, one call per store, and the batch endpoint:

```
amazon      ok=True  £2.75  https://www.amazon.co.uk/Robinsons-Double-Concentrate-Blackcurrant-Squash/dp/B017NVHMAY
asda        ok=True  £2.75  https://www.asda.com/groceries/product/blackcurrant-squash/.../3533719
tesco       ok=True  £3.75  https://www.tesco.com/shop/en-GB/products/268345446
sainsburys  ok=True  £3.75  https://www.sainsburys.co.uk/groceries/product/robinsons-double-strength-...
morrisons   ok=True  £2.75  https://groceries.morrisons.com/products/.../100918054
5/5 succeeded
```

Every URL is a real product page, not a search URL. The Tesco and Sainsbury's results were
obtained through the fallback path, because both block this host's egress IP at the edge.

Loyalty pricing was observed and represented correctly in the same batch: Tesco returned
`standard 3.75 / Clubcard 2.75`, Sainsbury's `standard 3.75 / Nectar 2.75`, each with
`loyalty_only: true` on the offer.

## Browser-level checks

- Cloudflare interstitial on ASDA is waited out; the search page renders and tiles are read.
- ASDA product pages can return a WAF block; the extractor detects the title and stays on the
  search page instead of retrying blindly.
- Amazon multipack confusion was reproduced and fixed: a page offering
  `£11.00 (Pack of 4)`, `£2.75 (single 1.75L)` and `£1.25 (1L)` now yields `£2.75` with the
  single-pack URL.
- Screenshots are written to temp files and removed.

## Bugs found and fixed during verification

| Symptom | Cause | Fix |
|---|---|---|
| Agent always failed with `Unrecognized flag: -p` | `opencode run` takes the prompt positionally | pass prompt as argv, not `-p` |
| Result always "Could not parse agent JSON" | CLI `--format json` emits JSONL events, not one object | collect `type:text` parts, then extract JSON |
| ASDA never returned a product URL | `button:has-text(...)` (Playwright syntax) used inside `page.evaluate` threw, aborting extraction before the URL step | valid CSS + separate `try`, URL extraction moved first |
| Amazon/Morrisons had empty page text | `\n` inside a Python `"""` string became real newlines, producing invalid JS | raw strings for the JS blocks |
| Cloudflare challenges returned as content | no interstitial wait | title/content polling before extraction |
| Batch of five took longer than one agent budget | sequential concurrency plus a slow store | semaphore + per-request timeout + snapshot of active model |

## Reader-only refactor (post-verification)

The earlier build had a fallback where, on a blocked page, OpenCode was asked to browse the
retailer itself with its own tools. That was wrong: it used the model's tooling instead of
ours, re-fetched data we had already collected, and inflated prompts with retailer
descriptions.

Current behaviour, verified after the refactor:

| Case | Result |
|---|---|
| ASDA, real product | `success:true`, £3.88, real product URL, `failure_type:null` |
| ASDA, made-up variant | `success:false`, `failure_type:size_mismatch`, note explains only the standard pack exists |
| Tesco, Chromium | `403 Access Denied` on search page, product page and JSON endpoints |
| Tesco, Firefox | 200, prices render, Clubcard captured — now the default engine for Tesco |
| Sainsbury's, Firefox | 200, prices render, Nectar captured — now the default engine |
| Prompt | 2,392 chars, no retailer list, no browsing guidance, no tool instructions |
| Tools offered | none — invocation is `opencode run --model X --format json <prompt>` |
| Data handed over | `page.text`, `page.html` (fallback only), `prices`, `offers`, `unit_price`, `tiles`, `json_ld` |

The service no longer calls an agent that can fetch anything. If the page cannot be read, the
request fails with a typed reason and zero token spend.

## Bug found while testing Gemini

The reader could return `{"status":"ok","price":null}` and the service would report
`success:true` with no price. Validation now treats an "ok" with no numeric price as
`price_not_found`, and failures always carry a human-readable message even when the model
supplied none. Both are covered by `validate_result`.

Also corrected a false assumption during review: Sainsbury's £2.75 on a Cadbury 180g bar is
the **standard** "LOW EVERYDAY PRICE", not a Nectar price. The page was checked before
treating a model's answer as wrong.

## Deliberately not verified

- **`docker compose up --build` inside this environment.** The Docker daemon is not running
  and the unprivileged user lacks socket access here (`permission denied while trying to
  connect to the Docker API`). The Dockerfile and compose file are provided, and the exact
  same code runs and passes on the host with the same dependency set, but the image build
  itself was not executed in this environment.
- **Retailer access from a different network.** Tesco/Sainsbury's behaviour from a
  residential IP (where the fallback would not be needed) was not observed.
- **Long-running stability.** Concurrency, memory and leak behaviour under sustained load
  were not soak-tested.
- **Every product on every retailer.** Verification used one product family across all five
  stores plus several spot checks. Layout drift on untested categories is possible.

## How to re-verify after a change

```bash
pytest -q                                  # offline contract tests
docker compose up -d --build && curl -s localhost:8000/health | jq
curl -s -X POST localhost:8000/prices -H 'Content-Type: application/json' \
  -d '{"product":"Robinsons Apple & Blackcurrant 1.75L Double Concentrate No Added Sugar Squash 1.75L","stores":["amazon","asda","tesco","sainsburys","morrisons"]}' | jq '.summary'
python bench/capture_payloads.py && python bench/run_bench.py   # if the prompt changed
```
