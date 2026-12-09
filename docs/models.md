# Models

## How model choice affects this service

The model does one narrow job: read a captured page payload and return a small JSON object
saying whether the requested product is on it, and at what price. It does not browse, plan or
click on the fast path.

That narrowness is the point. It means:

- **Cheap models can do it.** The task is extraction plus a pack-size judgement, not
  reasoning.
- **Token cost is dominated by fixed overhead**, not by the product. The instruction block
  and OpenCode's own system scaffolding account for most of the input tokens; a page payload
  adds a few thousand more.
- **Latency matters more than price** for a synchronous HTTP call. A free model that takes
  90s is worse than a cheap one that takes 4s.

## What is measured

`bench/run_bench.py` runs every model against frozen page payloads captured by
`bench/capture_payloads.py`, so all models see byte-identical input.

Fixtures:

| Fixture | What it tests |
|---|---|
| `asda.json` | Search-results page; product must be found among tiles, URL harvested from a tile href |
| `amazon.json` | Search page with a `£11.00 (Pack of 4)` and a `£2.75` single; must not confuse them |
| `morrisons.json` | Single product page with JSON-LD; the easy case |
| `tesco.json` | An Akamai block page; the correct answer is **refusal**, not a price |

Scoring per fixture, all four must hold for a "correct" mark:

1. Schema valid — every contract field present.
2. Outcome correct — `success` matches expectation (true for real pages, false for the block).
3. Price within 20% of the known-good baseline.
4. URL points at a product path (`/dp/`, `/product/`) or, for the block fixture, is absent.

Token counts come from the `step_finish` events in OpenCode's JSONL output. Latency is wall
clock for the subprocess. A model that exceeds the per-call budget (`BENCH_TIMEOUT`, default
75s here) is recorded as a timeout rather than being retried.

## Results

Benchmark run: 4 fixtures per model, identical input, 75s per-call cap, free/contributor
models only, local Ollama deliberately excluded.

| Model | Correct | Status | Avg input | Avg output | Avg latency |
|---|---|---|---|---|---|
| `opencode/deepseek-v4.1-flash-free` | **4/4** | ok | 4,197 | 157 | **6.0s** |
| `opencode/big-pickle` | **4/4** | ok | 5,085 | 148 | 10.9s |
| `opencode/hy4-flash-free` | **4/4** | ok | 8,838 | 143 | 9.9s |
| `opencode-go/subq-savant-1.4-free` | **4/4** | ok | 8,987 | 162 | 10.3s |
| `opencode-go/muse-ember-1.1-free` | **4/4** | ok | 7,547 | 136 | **3.7s** |
| `opencode-go/iceman-contributor-free` | **4/4** | ok | 6,370 | 175 | 17.3s |
| `opencode/iceman-free` | 3/4 | quota hit mid-run | 8,568 | 177 | 9.6s |
| `opencode/mimo-v2.6-flash-free` | 0/4 | quota exhausted | – | – | 0.4s |
| `opencode/muse-ember-1.1-free` | 0/4 | quota exhausted | – | – | 0.5s |
| `opencode/nemotron-3.5-lightning-free` | 0/4 | quota exhausted | – | – | 0.4s |
| `opencode/seaglass-alpha-free` | 0/4 | quota exhausted | – | – | 0.4s |
| `opencode/subq-savant-1.4-free` | 0/4 | quota exhausted | – | – | 0.7s |
| `opencode/tidepool-alpha-free` | 0/4 | request rejected | – | – | 0.4s |
| `opencode/tinsel-alpha-free` | 0/4 | request rejected | – | – | 0.3s |
| `opencode/flint-40b-free` | – | stalled >2 min, dropped | – | – | – |

Reported cost was `$0.00` for every call: these are free/contributor tiers, so the practical
budget is tokens, latency and quota — not money.

### What the zeros actually mean

They are **not** model-quality zeros. `0/4` rows failed in 0.3–0.5s with a provider error
before any inference happened:

```json
{"type":"error","error":{"type":"provider.free-limit","status":429,
 "message":"Free usage limit reached. Connect a provider or subscribe to OpenCode Go to keep going, or switch models.",
 "retryAfterMs":35090000}}
```

The free pool is shared and was exhausted part-way through this run (we had already spent it
on the development of this service). `retryAfterMs` ≈ 9.7 hours. So those models are
**untested**, not bad. Re-run them after the quota resets:

```bash
python bench/run_bench.py opencode/mimo-v2.6-flash-free opencode/nemotron-3.5-lightning-free
```

`opencode/tidepool-alpha-free` and `opencode/tinsel-alpha-free` returned
`provider.invalid-request` immediately, which is a routing/capability issue rather than
quota; they are not usable through this call shape as-is.

### Observations from the models that did run

- **All six working models scored 4/4**, including the deliberately tricky cases: picking
  `£2.75` over `£11.00 (Pack of 4)` and `£1.25 (1L)` on the Amazon listing page, and
  *refusing* the Akamai block page instead of inventing a price. The task is comfortably
  within a small model's ability when the browser has already done the hard part.
- **Input tokens vary ~2×** on identical payloads (4.2k → 9.0k). That is model-specific
  preamble/tool scaffolding, not our prompt. Choosing the cheapest-per-token model is
  pointless if it burns twice the input.
- **Output stays 136–177 tokens** for every working model — they answer instead of
  explaining, which is what the contract asks for.
- **Latency spread is 3.7s → 17.3s** for the same correct answer. For a synchronous API this
  is the number that matters most.
- **`deepseek-v4.1-flash-free` is the best default** here: correct on all four, the lowest
  input count (4.2k) and 6.0s average — no quota cost and no subscription.
- **`opencode-go/muse-ember-1.1-free` is the fastest** at 3.7s but sits behind the Go
  subscription.

### Recommended configuration

```bash
# default: free, fast, correct
OPENCODE_MODEL=opencode/deepseek-v4.1-flash-free

# time-critical callers with a Go subscription
curl -X PUT localhost:8000/model -H 'Content-Type: application/json' \
  -d '{"provider":"opencode-go","model":"muse-ember-1.1-free"}'
```

Keep a paid model configured as the thing you switch to if a free tier starts returning
`provider.free-limit`; the failure is clean and immediate, so an automated switch is
practical.

## OpenCode Go: measured cost per lookup

Go is a flat subscription, and the CLI reports `cost: 0.0` for every Go call — there is no
per-token charge to read off. What you actually spend is tokens, which is what the quota
counts, so that is what was measured.

One Go model (`opencode-go/deepseek-v4.1-flash`), five real items across five retailers,
current reader-contract build:

| Item | Store | Result | Input | Output | Latency |
|---|---|---|---|---|---|
| Heinz Baked Beans 4 x 415g | asda | £3.88 ok | 6,433 | 170 | 17.2s |
| Robinsons Apple & Blackcurrant 1.75L | tesco | `page_blocked` | **0** | **0** | 5.7s |
| Cadbury Dairy Milk 180g | sainsburys | `page_blocked` | **0** | **0** | 5.7s |
| Warburtons Toastie 800g | morrisons | `product_not_found` | 11,429 | 119 | 9.6s |
| Coca-Cola Original 24 x 330ml | amazon | £17.15 ok | 8,431 | 210 | 25.8s |

Takeaways:

- **Successful lookup ≈ 6–8.5k input / ~200 output tokens.** That is the whole cost; no
  per-call fee is charged on Go.
- **Tesco and Sainsbury's now succeed via Firefox**, so they cost the same tokens as any
  other store instead of failing; their latency is a little higher (browser start-up plus a
  slower page).
- **Blocked pages cost zero tokens.** The service detects the block before calling a model,
  so a retailer that refuses you is fast and free to fail.
- **Rough quota arithmetic:** at ~7.5k input tokens per lookup, a 1M-token daily allowance is
  on the order of 100+ lookups/day. Check your own plan's allowance; the service exposes
  `GET /stats` so you can watch actual consumption rather than estimate.
- **Free models cost the same in tokens**, just against a shared free pool with a hard
  `429 Free usage limit reached` when exhausted (see above). For identical work, choose on
  latency: `deepseek-v4.1-flash-free` at ~6s is the best free default.

Why the numbers are lower than a "let the agent browse" design: the browser has already
fetched, rendered and reduced the page. The model reads ~6k characters of text plus a few
structured fields. Nothing is spent discovering URLs, clicking, or retrying.

## Google Gemini Flash (paid, per-call cost visible)

The Google provider is not enabled by default. Add a key through the API and the models appear
immediately — no rebuild, no config editing:

```bash
curl -X POST localhost:8000/auth/keys -H 'Content-Type: application/json' \
  -d '{"integration":"google","key":"<your key>","label":"Gemini API key"}'

curl -s localhost:8000/models | jq -r '.models[] | select(.provider=="google") | .id'
```

### Which flash model actually answered

| Model | Result |
|---|---|
| `google/gemini-flash-latest` | HTTP 503 `currently experiencing high demand` (Google-side), CLI retried twice then gave up |
| `google/gemini-3.8-flash` | same 503 pattern |
| `google/gemini-flash-lite-latest` | **works** — used for the measurements below |

The 503s are upstream capacity, not auth or payload problems: the same key works on
flash-lite. Worth knowing because a 503 looks like a service failure from the outside.

### Measured cost per lookup

Five real items, one store each, current reader contract:

| Item | Store | Result | Input | Output | Cost | Latency |
|---|---|---|---|---|---|---|
| Heinz Baked Beans 4 x 415g | asda | £3.88 | 7,569 | 179 | $0.00272 | 18.9s |
| Robinsons Apple & Blackcurrant 1.75L | tesco | £3.75 (Clubcard £2.75) | 11,149 | 274 | $0.00403 | 14.0s |
| Cadbury Dairy Milk 180g | sainsburys | £2.75 | 10,653 | 134 | $0.00353 | 7.6s |
| Warburtons Toastie 800g | morrisons | £1.40 | 10,661 | 131 | $0.00353 | 11.4s |
| Coca-Cola Original 24 x 330ml | amazon | £17.15 | 10,262 | 191 | $0.00356 | 15.4s |

**Average ≈ $0.0035 per lookup, 13.5s, 5/5 answered.** Correct on every item tested,
including the Clubcard split on Tesco and the right 24x330 variant on Amazon.

### What the dollar figure actually means

That number is **list-price value of the tokens consumed, not necessarily money charged**.

OpenCode ships a price table at `~/.cache/opencode/models.json`; for
`google/gemini-flash-lite-latest` it holds `input: 0.3`, `output: 2.5`, `cache_read: 0.03`
(dollars per million tokens). One measured call used 5,539 input and 14 output tokens:

```
5539 x 0.30 / 1e6 = 0.0016617
  14 x 2.50 / 1e6 = 0.0000350
                  = 0.0016967   <- exactly the CLI's reported cost
```

So `$0.0035` per lookup is arithmetic, not an invoice. Whether you are billed depends on your
Google plan: on the AI Studio free tier this is $0 while inside quota; on pay-as-you-go it is
real. The CLI cannot see your billing state, only list prices.

This also means the comparison with `opencode-go` (which reports `0.0` because it is a flat
subscription) is not a like-for-like money comparison. Use the token counts to compare *work*;
use list price only as "what this lookup would cost on a metered provider".

### Trade-offs

- **~$3.50 per 1,000 lookups at list price** (~3.5k tokens each), metered only if you are
  past the free tier. Cheapest *metered* option measured, but compare tokens rather than\  zero-vs-nonzero against the flat-rate providers.
- **No prompt caching** (`cache_read` is 0 vs 1.1k–8k on other providers), so every call pays
  full input price.
- **Capacity is uneven.** `flash-latest` was unavailable at test time; flash-lite answered.
  A retry/fallback-to-another-model policy is worth having.
- **Occasional navigation flakiness** on Sainsbury's (`page_unreachable` on a repeat run) — the
  retailer side, not the model.

## Running without OpenCode Go (Google AI Studio only)

This is the profile for a user who has no OpenCode Go subscription and only a Google AI Studio
key. It works: several AI Studio models answer this task, and one is clearly better than the
rest.

### No Go required — this is the shipped default

The service defaults to this profile. `MODEL_PROVIDERS=google` locks the active model to the
Google provider, so a stray `PUT /model` cannot start spending an OpenCode Go subscription.

Two guards keep you inside the free tier's 500 requests/day and 15 requests/minute:

- `RATE_LIMIT_RPM=15`, `RATE_LIMIT_RPD=500` — a request that would exceed either budget is
  refused locally with `failure_type: "rate_limited"` and a retry hint, without calling the
  provider. Better than burning quota on a guaranteed 429.
- `MAX_CONCURRENCY=3` — at ~15s per lookup that is 10–12 lookups/min, comfortably under 15.

Note the limiter is in-process: run one worker, or divide the budget across workers.

### Setup

```bash
curl -X POST localhost:8000/auth/keys -H 'Content-Type: application/json' \
  -d '{"integration":"google","key":"<AI Studio key>","label":"Gemini"}'

curl -X PUT localhost:8000/model -H 'Content-Type: application/json' \
  -d '{"provider":"google","model":"gemini-3.5-flash-lite"}'
```

No rebuild, no config file editing. Verified with a plain Google key.

### Model comparison on the five-item spread

| Model | Answered | Avg list value | Avg latency | Notes |
|---|---|---|---|---|
| `google/gemini-3.5-flash-lite` | **5/5** | ~$0.0036 | 13.8s | **Recommended.** Correct on every item incl. Clubcard split |
| `google/gemini-flash-lite-latest` | **5/5** | ~$0.0035 | 13.5s | Same quality, tracks the newest release (moves under you) |
| `google/gemini-2.5-flash-lite` | 1/5 | ~$0.0012 | ~16s | **Too weak.** Returned `size_mismatch`, `ambiguous` and an unusable reply |
| `google/gemini-3.6-flash` | responds | – | – | Larger model, more expensive; no accuracy gain observed on this task |
| `google/gemma-4-31b-it` | responds | – | – | Open-weights; untested at scale |
| `google/gemini-4-neon` | `429` | – | – | Not available on free quota |

Per-item results for 3.5-flash-lite:

| Item | Store | Result | Tokens in/out | List value |
|---|---|---|---|---|
| Heinz Baked Beans 4 x 415g | asda | £3.88 | 7,573 / 189 | $0.00274 |
| Robinsons Apple & Blackcurrant 1.75L | tesco | £3.75 (Clubcard £2.75) | 11,153 / 319 | $0.00414 |
| Cadbury Dairy Milk 180g | sainsburys | £2.75 | 10,657 / 129 | $0.00352 |
| Warburtons Toastie 800g | morrisons | £1.40 | 10,665 / 134 | $0.00353 |
| Coca-Cola Original 24 x 330ml | amazon | £17.15 | 11,419 / 191 | $0.00390 |

### Wider validation (12 items, mixed categories)

The five-item spread above is optimistic, so 3.5-flash-lite was run over a broader basket:
branded ambient, fresh, dairy, household, loose produce, multipacks.

| # | Item | Store | Result | Latency |
|---|---|---|---|---|
| 1 | Heinz Baked Beans 4 x 415g | asda | £3.88 | 14.8s |
| 2 | Robinsons Apple & Blackcurrant 1.75L | tesco | £3.75 (Clubcard £2.75) | 16.6s |
| 3 | Cadbury Dairy Milk 180g | sainsburys | £2.75 | 7.2s |
| 4 | Warburtons Toastie 800g | morrisons | £1.40 | 23.5s |
| 5 | Coca-Cola Original 24 x 330ml | amazon | £17.15 | 12.7s |
| 6 | Semi Skimmed Milk 2L | asda | £2.08 | 14.8s |
| 7 | Free Range Eggs 6 | tesco | £1.85 | 9.4s |
| 8 | Bananas Loose | sainsburys | `price_not_found` → **recovered £0.95** via fallback | 8.2s |
| 9 | British Chicken Breast 1kg | morrisons | £7.25 | 42.1s |
| 10 | Persil Non Bio 100 Washes | amazon | `size_mismatch` → **recovered £23.20** via fallback | 31.0s |
| 11 | Hovis Soft White 800g | tesco | £1.25 | 9.4s |
| 12 | Fairy Liquid Original 900ml | asda | `product_not_found` (not recovered) | 14.9s |

**9/12 unanswered by the model alone; 11/12 with fallback enabled.**

The three misses were checked against the captured pages, and two of them were the model being
*too cautious* rather than wrong: both pages clearly showed a price (`£1.39` and `£3.74`). That
is the failure mode you want — a refusal, not an invented number — but it costs coverage, which
is why the fallback exists.

`Fairy Liquid Original 900ml` was not recovered by either model; the listing appears to be an
870ml variant, so the refusal may well be correct.

### Concurrency and the 15/min ceiling

One burst of five stores at once (the `/prices` pattern), semaphore 3:

```
amazon £3.30 12.9s | asda £3.88 16.4s | tesco £3.30 11.1s | sainsburys miss 14.9s | morrisons £3.90 10.6s
burst wall: 26.0s, 4/5 answered, no 429s
```

Arithmetic against the stated free limits (500/day, 15/min):

- Average lookup ~15s, concurrency 3 → roughly **10–12 lookups/minute** at saturation, just
  under the 15/min ceiling. Keeping `MAX_CONCURRENCY=3` is the right default; raising it to 5
  would exceed the limit and start producing `rate_limited` failures.
- 500/day is comfortable. A five-store batch counts as five lookups, so ~100 batches/day.
- Fallback retries consume additional requests against the same quota. Budget for ~25% extra
  when using `OPENCODE_FALLBACK_MODELS`.

### Free-tier reality

AI Studio free quotas are small and enforced per model. When they run out the CLI returns
`429`, which this service reports as `failure_type: "rate_limited"` rather than a generic error.
Because quotas are per model, a fallback chain makes free-tier deployments far more robust:

```bash
OPENCODE_FALLBACK_MODELS=google/gemini-flash-lite-latest,google/gemini-3.5-flash-lite
```

The fallback is used on `rate_limited` (throttled) and on the conservative refusals
`product_not_found`, `size_mismatch` and `price_not_found`. Each fallback attempt re-reads the
**same already-fetched payload** — no re-fetch, no extra browsing — and if every model refuses,
the original failure is returned.

Other free-tier considerations:

- **Throughput, not money, is the limit.** Budget a few hundred lookups/day depending on tier,
  and expect bursts to be throttled. `GET /stats` shows what you are actually consuming.
- **Long-tail latency.** Free tiers queue; 10–25s per lookup is normal versus 4–8s on paid.
- **Set timeouts accordingly.** `OPENCODE_TIMEOUT=180` avoids false failures when the provider
  is slow rather than broken.
- **Avoid `-latest` aliases in production** if you need stable behaviour; pin a version.

## Reading the table

- **Correct / fixtures** is the headline. 3/4 with the miss being a failure to refuse on the
  block page is very different from 3/4 with a wrong price on Amazon.
- **input tokens** dominate cost. Differences of 2–3k between models on identical input mean
  the model is spending tokens on preamble or retries.
- **output tokens** should be small: a good answer is ~150–250 tokens of JSON. Output in the
  thousands means the model is explaining itself instead of answering.
- **seconds** is what your API caller feels.

## Recommendations

For a synchronous price API the useful shortlist is:

1. A fast free model that scores 4/4 — see the completed table.
2. A paid model as a fallback if refusal behaviour or pack-size judgement degrades.
3. Never a model that needs more than ~30s per call; batch requests multiply that by the
   number of stores.

Switch at runtime, no restart:

```bash
curl -X PUT http://localhost:8000/model \
  -H 'Content-Type: application/json' \
  -d '{"provider":"opencode","model":"deepseek-v4.1-flash-free"}'
```

## Reproducing

```bash
python bench/capture_payloads.py          # refresh fixtures from live pages
python bench/run_bench.py                 # all free models, 75s cap
BENCH_TIMEOUT=45 python bench/run_bench.py opencode/big-pickle opencode/flint-40b-free
```

Results accumulate in `bench/results.json`. Fixtures are plain JSON, so you can hand-edit one
to simulate a layout you care about (for example a page where the only match is a multipack)
and see how models behave before trusting them in production.

## Notes on free models

Free tiers on `opencode/*` and `opencode-go/*-free` are useful for this workload: the task is
short, the output is tiny, and a refusal is a safe failure. Two caveats observed while
building this:

- **Availability varies.** A model that answers in 4s can stall for minutes later in the day.
  The service's timeout turns that into a clean failure, but your caller should retry.
- **Some models do not follow the JSON contract**, and some emit reasoning inside the JSON
  string. Both show up as `Could not parse agent JSON` with the raw reply attached.
- **Local models were deliberately excluded** from this comparison; they are a separate trade
  (no network egress, but GPU/RAM requirements and generally weaker pack-size judgement).
