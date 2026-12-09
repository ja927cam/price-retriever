# Architecture

## What this service is

A single-purpose HTTP service that answers one question:

> "What does this product cost at this retailer right now?"

It is **stateless**. It does not store products, history, schedules or prices. The calling
application owns all of that. This service only retrieves.

```
external app ──HTTP──> price-retriever ──> Playwright/Chromium ──> retailer site
                              │
                              └──> OpenCode CLI ──> model provider
```

## The core design decision

Most scrapers break constantly because they hard-code selectors. Most "AI scraping" demos
break for the opposite reason: they hand the whole browser to an LLM, which then burns
thousands of tokens clicking around and is non-deterministic.

This service splits the work at the point where each side is strongest:

| Stage | Owner | Why |
|---|---|---|
| Fetch and render | Playwright/Chromium | Deterministic, cheap (0 tokens), defeats JS-only pages, survives cookie walls |
| Decide "is this the right product?" | OpenCode + model | Fuzzy matching of pack sizes, variants, loyalty framing |
| Extract price + offer | OpenCode + model | Layouts differ per retailer and change weekly |

So the browser does all the mechanical work and the model only *reads a page and reports
what it sees*, exactly like a human would. That keeps a request at roughly 5–11k input
tokens instead of 50k+, and makes behaviour testable because the model's input is a plain
JSON document rather than a live browsing session.

## Request flow

1. `POST /price` validates the request (retailer allow-list, URL rules, SSRF guards).
2. A concurrency semaphore bounds parallel work (`MAX_CONCURRENCY`, default 3).
3. The active model is snapshotted once, so a `PUT /model` mid-request cannot change the
   model underneath a running job.
4. `fetch_via_browser` opens an isolated Chromium context, navigates to the product URL or
   the retailer's search URL, negotiates cookie banners and Cloudflare interstitials, then
   extracts:
   - canonical product URL
   - page title and product heading
   - JSON-LD blocks
   - price candidates (selectors, then a `£`-pattern fallback)
   - offer text (banners plus a regex pass over body text)
   - readable page text, product block first, then the full page
   - for Amazon: the visible search-result tiles (title / price / url)
5. `retrieve_with_browser` packs that into a small JSON document and sends a short
   instruction prompt to `opencode run --format json`.
6. The CLI's JSONL output is parsed, the model's JSON is validated and normalised
   (`success`, numbers coerced, offer quantities inferred), and returned.

## Browser engines

Chromium is the default. Tesco and Sainsbury's sit behind Akamai, which accepted Firefox from
this network while rejecting Chromium's fingerprint with `403 Access Denied` on every path,
including their JSON endpoints. So the engine is chosen per retailer:

```python
FIREFOX_STORES = {"tesco", "sainsburys"}
```

Both browsers are installed in the image (`playwright install chromium firefox`). This is a
fingerprint/egress issue, not a selector issue: with Firefox the same search pages render
prices normally, and loyalty pricing (Clubcard/Nectar) is captured as before.

## Self-handled recovery

When a search-based lookup fails with `product_not_found`, `size_mismatch` or
`page_not_product`, the service retries once by itself with a tightened query (brand +
variant + size, filler words dropped) before reporting the failure. That is the "we handle it
ourselves" branch of the fail-type contract; nothing is delegated back to the model's tooling.

## The reader contract

The model is a page reader, not an agent. It receives one captured page and returns one JSON
object. It is explicitly told not to fetch, search or use tools, and no tool is offered on
this path — the CLI is invoked with a prompt only.

It answers with one of two shapes:

```json
{"status":"ok", "price":..., "pricing":{...}, "offer":{...}, ...}
{"status":"fail", "fail_type":"product_not_found|size_mismatch|page_blocked|page_not_product|price_not_found|ambiguous", "note":"..."}
```

`fail_type` becomes the API's `failure_type`, so a caller can distinguish "we could not reach
the page" from "that product does not exist there" without parsing prose.

If the page cannot be fetched at all, or is a block/CAPTCHA page, the service never calls a
model: it returns `page_blocked` or `page_unreachable` immediately. That is both faster and
cheaper — there is nothing on the page to read.

## What the reader is given

Only what a person would need, and nothing else:

| Field | Why |
|---|---|
| `requested_product` | What to look for |
| `page.url`, `page.title` | Orientation; is this the right product page? |
| `page.text` | Readable page text, product block first, capped (~6k chars) |
| `page.html` | Only when the page has almost no readable text |
| `page.prices` | Price elements already located in the DOM |
| `page.offers` | Offer text already located in the DOM |
| `page.unit_price` | Unit price string as displayed |
| `page.tiles` | Search-result tiles (title, price, url) for listing pages |
| `page.json_ld` | Structured data when present |

The prompt itself is ~2.4k characters: rules, the JSON contract, the fail taxonomy. There is
no retailer list, no search-URL table and no browsing guidance, because the model does not
navigate.

## Isolation and cleanup

- One `BrowserContext` per request, never reused, so no cookies or sessions leak between
  callers.
- Contexts and pages are closed in a `finally` block.
- Screenshots, when taken, go to a temp file and are deleted by the caller.
- Chromium runs headless with `--no-sandbox` inside the container and a realistic desktop
  viewport/user-agent profile.

## What deliberately does not exist

No database, no Redis, no cache, no scheduler, no job queue, no plug-in framework, no
frontend. Those belong to the application that calls this service. Keeping them out is what
lets the whole thing fit in one container and be reasoned about in one sitting.

## Module map

| Path | Role |
|---|---|
| `app/main.py` | FastAPI app, startup/shutdown of the browser |
| `app/api.py` | All routes: price, batch price, models, auth, stats, health |
| `app/schemas.py` | Pydantic request/response contracts (incl. `pricing`, `offer`) |
| `app/config.py` | Env config, supported retailers, thread-safe active model |
| `app/agent/runner.py` | Prompt construction, CLI invocation, output parsing, validation |
| `app/agent/runner_browser.py` | Playwright fetch + page-feature extraction |
| `app/agent/instructions.md` | Full agent brief used by the fallback (browsing) path |
| `app/browser/chromium.py` | Browser lifecycle, stealth context, health check |
| `app/browser/inspection.py` | Small page helpers (html, text, dom, screenshot, click, type) |
| `app/retailers/*.py` | Per-retailer domains, search URLs, layout hints |
| `bench/` | Model benchmark harness and fixtures |
| `docs/` | This documentation |
