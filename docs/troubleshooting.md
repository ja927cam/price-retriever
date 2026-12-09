# Troubleshooting and operations

## First moves for any problem

```bash
curl -s http://localhost:8000/health | jq
docker compose logs --tail=100 price-retriever
```

`/health` separates the three moving parts:

- `api: ok` — FastAPI is up (you got a response at all)
- `opencode: ...` — the CLI answered `--version`; otherwise the failure text is shown
- `browser: ok` — Chromium launched a context; otherwise the Playwright error is shown

`status: degraded` means one of the last two failed, which is where you look next.

---

## "It returns success:false with an error about bot protection"

Expected for some retailers from some networks. Tesco and Sainsbury's sit behind Akamai and
will refuse a datacentre IP. The service does not attempt to defeat that; it reports it.

What it does instead:

- Attempts the browser path first.
- Detects `Access Denied` / `Reference #18` in the page text.
- Falls back to OpenCode's own fetch tooling, which uses a different egress path.
- If that also fails, returns `success:false` with the retailer's block described.

If a retailer is blocked from *every* path, the honest fix is a different egress (residential
proxy, different region) or accepting the gap. Not selectors, not retries.

---

## "ASDA returns 403 / 'Sorry, you have been blocked'"

Two distinct ASDA behaviours:

- **Search pages** render fine through Playwright. The service therefore stays on the search
  page and reads the product tiles rather than opening a product page.
- **Product pages** can trigger the Cloudflare WAF for a datacentre IP. Opening one costs you
  a blocked page and nothing else.

That is why an ASDA result often has a `product_url` pointing at a real
`/groceries/product/...` href harvested from the tile, while the page actually rendered was
the search listing. The URL is real; it just was not fetched.

If ASDA starts failing entirely, check whether the tiles are loading at all:

```bash
python - <<'PY'
import asyncio
from app.agent.runner_browser import fetch_via_browser
d = asyncio.run(fetch_via_browser("asda", "Heinz Baked Beans 4 x 415g"))
print(d["final_url"]); print(len(d["price_candidates"]), "prices")
print(len(d.get("search_tiles") or []), "tiles")
PY
```

Zero candidates on a page with a title suggests the extraction selectors have drifted; a
blocked page has a distinctive title.

---

## "Product URL is missing or points at a search page"

Order of preference inside the extractor:

1. `<link rel="canonical">` when it looks like a product path (`/dp/`, `/product/`,
   `/products/`).
2. A product link whose surrounding tile text matches the requested brand.
3. The first product link on the page.

For Amazon search results, the tiles are handed to the model as structured data
(`title`, `price`, `url`) so it can select the correct pack and return that URL. If all
candidates are `null`, the page genuinely had no product links — usually a category page or
a block page.

---

## "The price is from the wrong pack size"

This is the failure mode the design spends the most effort on. On a search page, several
sizes of the same product are visible: `£11.00 (Pack of 4)`, `£2.75 (single 1.75L)`,
`£1.25 (1L)`. Picking the first price would be wrong most of the time.

Mitigations:

- Search tiles are captured with their titles, not just prices.
- The prompt requires matching brand, variant **and** pack size, and allows multipacks only
  when that is what the caller asked for.
- `confidence` drops when the match is probable rather than exact.

If you see a wrong size consistently, capture the payload for that product and inspect what
the model was given before changing anything:

```bash
python - <<'PY'
import asyncio, json
from app.agent.runner_browser import fetch_via_browser
d = asyncio.run(fetch_via_browser("amazon", "Robinsons Apple & Blackcurrant 1.75L"))
print(json.dumps(d.get("search_tiles"), indent=2)[:2000])
PY
```

---

## "Agent timed out after Ns"

The invocation exceeded `OPENCODE_TIMEOUT`. Common causes:

- The fallback (browsing) path is slow because the model is deliberating or retrying.
- A slow or rate-limited free model.
- `MAX_CONCURRENCY` too high for the host, so calls queue behind each other.

Mitigations: raise `OPENCODE_TIMEOUT`, lower `MAX_CONCURRENCY`, or pick a faster model
(see `docs/models.md`). A timeout is returned as a normal failure with a clear message; it
does not crash the worker.

---

## "Could not parse agent JSON"

The model replied with prose, or with JSON shaped differently from the contract. The error
includes the first few hundred characters of the raw reply so you can see which.

Validation is deliberately strict about shape and lenient about content: missing
`pricing` is synthesised from `price`, string numbers are coerced, unknown `availability` is
coerced to `unknown`. If a model keeps failing this, it is not suitable for the job — check
the benchmark table rather than loosening the parser.

---

## "PUT /model returns 400"

The model is not in this install's list. Check the exact identifier:

```bash
curl -s http://localhost:8000/models | jq -r '.models[] | "\(.provider)/\(.id)"'
```

Use that exact string. Variants appear as `provider/model#variant`; passing the part before
`#` is accepted only when it uniquely identifies one model.

---

## Port 8000 already in use

Something else is bound to the port — a previous container, a different dev server, or a
stray uvicorn. Find and stop the right one:

```bash
ss -tlnp | grep 8000
```

Then `docker compose down` or kill the stray PID. Note that `docker ps` requires docker
group membership on most hosts; `sudo docker ps` works but leaves root-owned state, so
prefer fixing group membership once.

---

## Docker permission denied on /var/run/docker.sock

```bash
sudo usermod -aG docker "$USER"   # then log out and back in
sudo systemctl enable --now docker
```

Until then `docker compose` cannot talk to the daemon at all, which looks like
`ECONNREFUSED` in clients only because the service was never started.

---

## Postman says ECONNREFUSED

The service is not listening. Either the container is down or you are running the app
directly and it exited. Verify independently of Postman:

```bash
curl -s http://localhost:8000/health
```

If that fails, the problem is the service, not Postman. If it succeeds and Postman still
fails, check the environment selector — `{{baseUrl}}` must resolve to `http://localhost:8000`
by selecting the `Price Retriever - Local` environment.

---

## Memory growth over time

Each request creates and destroys a browser context. Leaks usually mean a context was not
closed — check for exceptions thrown between `new_context()` and the `finally` block in
`runner_browser.fetch_via_browser`. Restarting the container is a valid stopgap; a steady
climb under load with no exceptions suggests raising `MAX_CONCURRENCY` is not safe on that
host.

---

## Reading a failure without a debugger

Every failure carries the reason the model gave. Useful triage:

| Error contains | Likely cause |
|---|---|
| `Access Denied`, `Reference #18` | Akamai block on this egress |
| `blocked`, `Attention Required`, `Just a moment` | Cloudflare challenge |
| `category listing`, `search results page` | Browser landed somewhere that is not a product |
| `no listing matches`, `different pack size` | Correct refusal — the product is not on that page |
| `timed out` | Budget, host load or slow model |
| `Could not parse agent JSON` | Model not following the contract |
| `opencode CLI not found` | Image built without the CLI |
