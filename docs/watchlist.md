# Watchlist, digests and the web UI

The service can watch products for you and email when they drop to a price you set. This is
the only part of the system that stores anything, and it stores exactly one SQLite file.

## How it works

```
scheduler (every 30s)
  └─ due watches?  ── yes ──> fetch page ──> fingerprint unchanged? ── yes ──> reuse cached answer (0 tokens)
                                          └─ changed / new ──────────> model reads page
  └─ 05:00 reached and digest not yet sent today?
        └─ one email listing every watch at or below its target
```

- **Checks** are spread to fit the provider budget: with `RATE_LIMIT_RPD` lookups per day and
  N watches, each watch is checked about `RPD / N` times daily, never more often than
  `WATCH_MIN_INTERVAL` (default 300s).
- **Alerts are batched**, not per check: one digest per day at `DIGEST_HOUR` (default 05:00
  container time). A brief dip therefore cannot flood your inbox, and you get one email that
  lists everything currently under target, ordered by how far below it is.
- **Cache** stores a fingerprint per product page built from distinct prices and purchase
  methods (not raw text, so delivery dates and carousels do not invalidate it). If the page is
  unchanged, the stored answer is reused and no model call is made.
- **Failures** are recorded per check (`last_status`, `last_error`) and shown in the UI; a
  failed email is stored with `ok=0` and the reason, never silently dropped.

## Web UI

`GET /ui` — plain server-rendered page, no build step:

- table of watched items with last price, target, status, last-checked time
- add form (product, retailer, target price, emails)
- edit target price inline, pause/resume, delete, check now
- "Send digest now" and "Check all due now"
- recent alerts with delivery status
- footer showing the scheduler interval and next digest time

Protect it with basic auth if it is reachable beyond your LAN:

```bash
UI_USER=james
UI_PASSWORD=...
```

## API

```bash
# add a watch
curl -X POST localhost:8000/watch -H 'Content-Type: application/json' -d '{
  "product": "Heinz Baked Beans 4 x 415g",
  "store": "amazon",
  "target_price": 3.20,
  "emails": ["james@theashwoods.com"]
}'

curl localhost:8000/watches            # list
curl -X PATCH localhost:8000/watch/1 -H 'Content-Type: application/json' -d '{"target_price":2.80}'
curl -X POST localhost:8000/watch/1/check    # check immediately
curl localhost:8000/notifications      # what was sent, and whether it worked
curl -X POST localhost:8000/digest/run # send the digest now
curl localhost:8000/watches/status     # interval, next digest, cache size
```

`target_price` is inclusive: a price equal to the target counts as below target.

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `DATA_DIR` | `/data` | Where the SQLite file lives (mount a volume) |
| `SCHEDULER_ENABLED` | `1` | Run the background loop |
| `WATCH_MIN_INTERVAL` | `300` | Floor on seconds between checks of one watch |
| `WATCH_BATCH` | `5` | Watches per pass |
| `WATCH_POLL_SECONDS` | `30` | How often the loop looks for due work |
| `DIGEST_HOUR` / `DIGEST_MINUTE` | `5` / `0` | When the daily digest is sent |
| `DIGEST_ENABLED` | `1` | Disable to check without emailing |
| `MAIL_HOST` … | – | SMTP details; without them, `msmtp` on the host is used |
| `UI_USER` / `UI_PASSWORD` | – | Enable HTTP basic auth on `/ui` |

## Email

Two transports, tried in order:

1. **SMTP** when `MAIL_HOST` is set (`MAIL_PORT`, `MAIL_USER`, `MAIL_PASSWORD`, `MAIL_FROM`,
   `MAIL_TLS=starttls|ssl|none`). This is what you want in a container.
2. **msmtp** with an existing account, if no SMTP host is configured. Convenient on a machine
   that already sends mail.

If neither works the digest is recorded as failed with the error text; the watch list is
unchanged and the next day's digest retries.

## Single container, one volume

```yaml
services:
  price-retriever:
    volumes:
      - opencode-config:/home/appuser/.config/opencode   # model credentials
      - watch-data:/data                                 # watches + cache + alerts
```

Nothing else persists. `docker compose down && up` keeps your watches; deleting the
`watch-data` volume resets everything.

## Testing without waiting for 05:00

```bash
curl -X POST localhost:8000/digest/run        # same email the scheduler would send
curl -X POST localhost:8000/watch/1/check     # force one price check
```
