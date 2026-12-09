# Deployment

## Container image

Everything runs in one image. No host-side browser, no host-side OpenCode.

`Dockerfile` summary:

- Base `python:3.12-slim` for a small, reproducible starting point.
- Node 20 via NodeSource, then `npm install -g opencode-ai@latest` for the CLI.
- Chromium's shared-library dependencies (libnss3, libgbm1, libasound2, GTK, …) installed
  explicitly so Playwright can run headless without a desktop environment.
- Python dependencies from `requirements.txt`, then `playwright install --with-deps chromium`.
- Application copied to `/app`, non-root `appuser` with a home directory, since OpenCode
  stores credentials under `$HOME/.config/opencode`.
- `EXPOSE 8000`, plus a `HEALTHCHECK` that hits `/health`.

### Reproducibility

Pin what you care about reproducing. The Python dependencies are pinned in
`requirements.txt`. The OpenCode CLI is installed at `@latest`; if you need bit-for-bit
rebuilds, replace that with an explicit version (`npm install -g opencode-ai@<version>`),
and consider pinning the Playwright/Chromium pair by keeping `playwright` pinned in
`requirements.txt` (its Chromium build is then deterministic).

## docker compose

```yaml
services:
  price-retriever:
    build: .
    ports:
      - "8000:8000"
    environment:
      - OPENCODE_MODEL=${OPENCODE_MODEL:-google/gemini-3.5-flash-lite}
      - OPENCODE_FALLBACK_MODELS=${OPENCODE_FALLBACK_MODELS:-google/gemini-flash-lite-latest}
      - OPENCODE_TIMEOUT=${OPENCODE_TIMEOUT:-180}
      - BROWSER_TIMEOUT=${BROWSER_TIMEOUT:-30000}
      - MAX_CONCURRENCY=${MAX_CONCURRENCY:-3}
    volumes:
      - opencode-config:/home/appuser/.config/opencode
    restart: unless-stopped

volumes:
  opencode-config:
```

Bring it up:

```bash
docker compose up -d --build
curl http://localhost:8000/health
docker compose logs -f
```

The named volume `opencode-config` persists credentials and OpenCode settings across image
rebuilds. It does **not** persist browser state — contexts are per-request and discarded.

## Environment variables

| Variable | Default | Purpose |
|---|---|---|
| `OPENCODE_MODEL` | `google/gemini-3.5-flash-lite` | Active model (`provider/model[#variant]`). Needs a Google AI Studio key unless overridden |
| `OPENCODE_FALLBACK_MODELS` | `google/gemini-flash-lite-latest` | Comma-separated backups used on throttle or conservative refusal |
| `OPENCODE_TIMEOUT` | `180` | Seconds before an agent invocation is killed |
| `BROWSER_TIMEOUT` | `30000` | Playwright navigation timeout, milliseconds |
| `MAX_CONCURRENCY` | `3` | Simultaneous retrievals/browser contexts |
| `OPENCODE_CONFIG_DIR` | `~/.config/opencode` | Where credentials are read from |

Copy `.env.example` to `.env` and adjust. Also note that `MAX_CONCURRENCY` directly bounds
memory: each Chromium context is a few hundred MB.

## Authentication

There are two supported ways to get a provider key into the container. Neither puts a
credential in an image layer.

### In-band, via the API (recommended)

```bash
curl -X POST http://localhost:8000/auth/keys \
  -H 'Content-Type: application/json' \
  -d '{"integration":"opencode-go","key":"oc_sk_...","label":"OpenCode Go"}'

curl http://localhost:8000/auth          # confirm, secrets masked
```

The key is imported through `opencode auth import` into the mounted config volume.

### Out-of-band, from a machine that is already authenticated

```bash
opencode auth export > creds.json
docker compose exec -T price-retriever opencode auth import < creds.json
rm creds.json
```

Or seed the volume once with a throwaway container:

```bash
docker compose run --rm -T price-retriever opencode auth import < creds.json
```

### Verify the container can actually invoke OpenCode

```bash
docker compose exec price-retriever opencode --version
docker compose exec price-retriever opencode run --model opencode/deepseek-v4.1-flash-free \
  --format json 'Return only this JSON: {"success": true, "price": 1.00}'
```

If that prints JSONL with a `text` part, non-interactive execution works. If it complains
about credentials, re-check the auth step above.

## Choosing an initial model

The shipped default is `google/gemini-3.5-flash-lite`, because it is the configuration that
works with **no OpenCode Go subscription** — only a Google AI Studio key. If you do have Go,
override it at deploy time:

```yaml
environment:
  - OPENCODE_MODEL=opencode-go/deepseek-v4.1-flash
  - OPENCODE_FALLBACK_MODELS=
```

Runtime switching needs neither, and is the recommended way to A/B a model:

```bash
curl -X PUT http://localhost:8000/model \
  -H 'Content-Type: application/json' \
  -d '{"provider":"opencode-go","model":"deepseek-v4.1-flash"}'
```

The active model lives in a process-wide variable seeded from `OPENCODE_MODEL`, and every
retrieval snapshots it before starting, so a switch never changes the model mid-request.
See `docs/models.md` for measured accuracy, latency and cost per model.

## Resource sizing

- A retrieval is dominated by Chromium plus one short model call. 1 vCPU and ~1.5 GB is
  comfortable for `MAX_CONCURRENCY=3`; give 2 vCPU / 2 GB+ if you want to raise it.
- Batch calls fan out to one agent per store; with five stores and concurrency 3, expect the
  batch to take roughly two waves of the slowest store.
- No persistent disk is required beyond the small config volume.

## Deploying to a home server / NAS

The whole thing is one compose project. On the target host:

```bash
git clone https://github.com/ja927cam/price-retriever ~/price-retriever
cd ~/price-retriever
cp .env.example .env          # then set MAIL_* and optionally OPENCODE_MODEL
docker compose up -d --build
```

Or from a workstation, using the bundled script (pulls, keeps `.env`, rebuilds, waits for
health, prints the UI link):

```bash
./scripts/deploy.sh james@10.77.0.10
```

Then authenticate the model once and open the UI:

```bash
curl -X POST http://HOST:8000/auth/keys -H 'Content-Type: application/json' \
  -d '{"integration":"google","key":"<AI Studio key>"}'
open http://HOST:8000/ui
```

Notes for 24/7 operation:

- `restart: unless-stopped` on the service, and a container `HEALTHCHECK` that hits `/health`,
  so Docker restarts it if the API stops answering.
- Two volumes only: `opencode-config` (credentials) and `watch-data` (watches, cache, alert
  history). Nothing else survives a rebuild.
- The scheduler runs inside the same process; no cron, no sidecar.
- Build takes several minutes the first time because it installs Chromium **and** Firefox plus
  the OpenCode CLI. Subsequent rebuilds reuse those layers.
- If the host is behind a firewall, only port 8000 needs exposing on the LAN. Prefer
  `UI_USER`/`UI_PASSWORD` or a reverse proxy if it is reachable more widely.

## Reverse proxy notes

If you put nginx or Caddy in front:

- `POST /prices` is slow by design (agent + browser). Set `proxy_read_timeout` to at least
  300s, or callers will see 504s that look like service failures.
- Do not enable response buffering changes that break the `/docs` Swagger UI.
- Terminate TLS at the proxy; the service itself speaks plain HTTP on 8000.

## Upgrading

```bash
git pull
docker compose up -d --build
```

Credentials and the selected model survive in the volume. In-flight requests are not
preserved across a restart; the calling application should retry.
