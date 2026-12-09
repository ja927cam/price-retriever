#!/usr/bin/env bash
# Deploy / update the price retriever on a Docker host.
#
#   ./scripts/deploy.sh                 # deploy to the current machine
#   ./scripts/deploy.sh james@host      # deploy over ssh
#
# Idempotent: pulls, keeps an existing .env, rebuilds, waits for health, prints the UI URL.
set -euo pipefail

TARGET="${1:-}"
REMOTE_DIR="${REMOTE_DIR:-price-retriever}"
REPO="${REPO:-https://github.com/ja927cam/price-retriever}"
PORT="${PORT:-8000}"

remote() {
  if [ -n "$TARGET" ]; then ssh "$TARGET" "$@"; else bash -c "$*"; fi
}

echo "==> ensuring repo at ~/$REMOTE_DIR"
remote "mkdir -p ~/$REMOTE_DIR && cd ~/$REMOTE_DIR && \
  if [ -d .git ]; then git fetch --quiet origin && git reset --hard --quiet origin/main; \
  else git clone --quiet $REPO . ; fi && git log --oneline -1"

echo "==> ensuring .env"
remote "cd ~/$REMOTE_DIR && if [ ! -f .env ]; then \
  cp .env.example .env && \
  echo '   created .env from .env.example — edit it with your Google key and SMTP settings'; \
fi"

echo "==> building and starting"
remote "cd ~/$REMOTE_DIR && docker compose up -d --build"

echo "==> waiting for health"
for i in $(seq 1 60); do
  if remote "curl -fsS -m 5 http://127.0.0.1:$PORT/health >/dev/null 2>&1"; then
    echo "   healthy after ${i}0s"
    break
  fi
  sleep 10
done

remote "curl -s http://127.0.0.1:$PORT/health || true"
echo
if [ -n "$TARGET" ]; then
  HOST="${TARGET#*@}"
  echo "UI:   http://$HOST:$PORT/ui"
  echo "API:  http://$HOST:$PORT/docs"
else
  echo "UI:   http://localhost:$PORT/ui"
fi
echo
echo "Next: add your Google key if the container is fresh:"
echo "  curl -X POST http://${HOST:-localhost}:$PORT/auth/keys -H 'Content-Type: application/json' \\"
echo "    -d '{\"integration\":\"google\",\"key\":\"<AI Studio key>\"}'"
