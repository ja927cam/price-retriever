#!/usr/bin/env bash
# Post-deploy verification. Exits non-zero if anything essential is broken.
#
#   ./scripts/smoke.sh http://localhost:8000 [email]
set -uo pipefail

BASE="${1:-http://localhost:8000}"
EMAIL="${2:-}"
fail=0

check() {                 # check <name> <command...>
  local name="$1"; shift
  if "$@" >/dev/null 2>&1; then echo "  ok    $name"; else echo "  FAIL  $name"; fail=1; fi
}

json() { curl -fsS -m 30 "$@"; }

echo "== health"
json "$BASE/health" | python3 -c "
import json,sys
d=json.load(sys.stdin)
print('  status', d['status'], '| model', d['model'], '| browser', d['browser'])
sys.exit(0 if d['status']=='ok' else 1)" || fail=1

echo "== endpoints"
check "GET /models"   json "$BASE/models"
check "GET /model"    json "$BASE/model"
check "GET /watches"  json "$BASE/watches"
check "GET /watches/status" json "$BASE/watches/status"
check "GET /ui"       curl -fsS -m 15 "$BASE/ui"

echo "== live lookup (asda)"
curl -fsS -m 180 -X POST "$BASE/price" -H 'Content-Type: application/json' \
  -d '{"store":"asda","product":"Heinz Baked Beans 4 x 415g"}' \
  | python3 -c "
import json,sys
d=json.load(sys.stdin)
print('  price', d['price'], '| failure_type', d['failure_type'])
sys.exit(0 if d['success'] else 1)" || fail=1

if [ -n "$EMAIL" ]; then
  echo "== watch + digest to $EMAIL"
  ID=$(curl -fsS -m 30 -X POST "$BASE/watch" -H 'Content-Type: application/json' \
        -d "{\"product\":\"Heinz Baked Beans 4 x 415g\",\"store\":\"asda\",\"target_price\":99,\"emails\":[\"$EMAIL\"]}" \
        | python3 -c "import json,sys;print(json.load(sys.stdin)['id'])")
  echo "  watch $ID created"
  curl -fsS -m 240 -X POST "$BASE/watch/$ID/check" | head -c 200; echo
  curl -fsS -m 60 -X POST "$BASE/digest/run" | head -c 200; echo
  check "digest queued" true
fi

echo
if [ "$fail" = "0" ]; then echo "SMOKE OK"; else echo "SMOKE FAILED"; fi
exit "$fail"
