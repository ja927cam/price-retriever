# Development guide

## Local run without Docker

Docker is the supported path, but iterating inside a container is slow. The app runs on the
host if you have Python 3.11+, Poetry/uv/venv, Node (for OpenCode) and a Playwright Chromium.

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
playwright install chromium
uvicorn app.main:app --reload --port 8000
```

The OpenCode CLI must already be on `PATH` and authenticated (`opencode auth list`).

## Tests

```bash
pytest -v
```

The suite is split so that nothing needs the network or a paid model:

| File | Covers |
|---|---|
| `tests/test_validation.py` | Request validation, URL/SSRF rules, JSON extraction, result normalisation |
| `tests/test_api.py` | `/price` happy path, invalid store, missing product, URL guards, agent failure, malformed output, timeout |
| `tests/test_models.py` | Model listing, current model, switching, invalid selection, auth listing |
| `tests/test_browser.py` | Real Playwright launch, DOM read, screenshot capture against `about:blank`/fixtures |

Agent calls are mocked with `unittest.mock.AsyncMock` on `app.api.retrieve_with_browser`, so
the API contract is tested without spending tokens.

To exercise the real browser path without hitting a retailer, feed a fixture:

```bash
python - <<'PY'
import asyncio
from app.browser.chromium import get_manager
from app.browser.inspection import navigate, get_text, take_screenshot, current_url

async def main():
    ctx = await get_manager().new_context()
    page = await ctx.new_page()
    await page.set_content("<h1>Heinz Baked Beans</h1><span class='price'>£3.88</span>")
    print(await current_url(page))
    print((await get_text(page))[:80])
    print(await take_screenshot(page))
    await ctx.close()

asyncio.run(main())
PY
```

## The benchmark harness

`bench/` exists so model choices are made from measurements rather than vibes.

```bash
python bench/capture_payloads.py   # write bench/fixtures/*.json from live pages
python bench/run_bench.py          # benchmark every free model on those fixtures
python bench/run_bench.py opencode/big-pickle opencode/flint-40b-free
```

- `capture_payloads.py` runs the real browser fetch once per store and freezes the payload.
  Every model is then scored against **identical input**, so differences are the model's,
  not the web's.
- `run_bench.py` spawns `opencode run --format json` per model per fixture, reads the token
  counts out of the `step_finish` events, times the call, and scores the returned JSON:
  - schema validity (all contract fields present)
  - outcome correctness (`success` matches expectation)
  - price within 20% of the known-good baseline
  - URL pointing at a product path
- Results accumulate in `bench/results.json`; the write-up lives in `docs/models.md`.

Fixtures include a deliberately blocked page (`tesco.json`), which tests whether a model
*refuses* rather than hallucinating. Treat "refused correctly" as a pass.

## Adding a retailer

Three small edits, no framework:

1. Create `app/retailers/<name>.py` with the same `INFO` dict shape:

```python
INFO = {
    "id": "waitrose",
    "name": "Waitrose",
    "domains": ["waitrose.com"],
    "search_url": "https://www.waitrose.com/ecom/shop/search?&searchTerm={query}",
    "hints": """
Waitrose specifics:
- Price in JSON-LD offers, then [data-testid="product-price"]
- myWaitrose offers are loyalty pricing - keep separate
""",
}
```

2. Register it in `app/retailers/__init__.py` (`RETAILERS` dict). That automatically adds its
   domains to `ALLOWED_DOMAINS`, so navigation and URL validation work.
3. Add the identifier to `SUPPORTED_STORES` in `app/config.py`.

Then capture a fixture and run one request. If the browser can load the site, it usually
works immediately; the hint text only nudges the model.

## Changing the parser prompt

`MINIMAL_PARSE_PROMPT` in `app/agent/runner.py` is the contract for the fast path. Keep it:

- **Short.** Every token there is paid on every request.
- **Outcome-focused.** Say what a correct answer looks like, not how to click.
- **Explicit about pack size and loyalty pricing**, because those are where silent errors
  hide.

After editing, re-run `bench/run_bench.py` for a couple of models before trusting it — a
prompt tweak that helps one model can regress another.

The long-form brief in `app/agent/instructions.md` is only used on the fallback path where
the agent browses by itself. It is allowed to be verbose.

## How the fast path is assembled

```
fetch_via_browser(store, product, url)
    └── Chromium: navigate, cookies, Cloudflare wait, canonical/title/tiles/prices/text
MINIMAL_PARSE_PROMPT + json.dumps({store, requested_product, fetched})
    └── opencode run --model <active> --format json <prompt>
         └── JSONL events -> text parts -> extract_json -> validate_result -> PriceResponse
```

Two rules worth preserving:

1. **Do not let the parser browse.** If it needs to browse, use the fallback path
   deliberately; otherwise token use and latency explode.
2. **Do not let the fetcher guess.** It collects evidence (titles, prices, tiles); judging
   identity is the model's job.

## Adding a field to the response

1. Add it to the relevant Pydantic model in `app/schemas.py`.
2. Populate it in `validate_result` (`app/agent/runner.py`), with explicit coercion and a
   sane default, so older models that omit the field still work.
3. Mention it in `MINIMAL_PARSE_PROMPT` and in `app/agent/instructions.md`.
4. Map it through in `app/api.py` where the response is constructed.
5. Add a test in `tests/test_validation.py` for the normalisation.

Fields that are absent must degrade to `null`/`false`, never raise.

## Code style

Plain modules, no dependency injection, no service layer. Functions are small and named for
what they do. Anything that talks to the network or a subprocess takes a timeout. Anything
that opens a resource closes it in `finally`. Comments explain *why*, not *what*.
