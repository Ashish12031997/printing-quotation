#!/usr/bin/env bash
# Smoke-test the quotation API. Expects it running on localhost:8000
# (uvicorn api:app --port 8000, or docker compose up).
# Override with: BASE_URL=http://localhost:8000 ./test-api.sh
set -e
cd "$(dirname "$0")"
BASE="${BASE_URL:-http://localhost:8000}"

echo "== GET /health =="
curl -s "$BASE/health"; echo

echo "== GET /materials =="
curl -s "$BASE/materials"; echo

echo "== POST /quote (flange .forma upload, PETG) =="
curl -s -F "file=@examples/flange_mm.forma" -F "material=PETG" "$BASE/quote"; echo

echo "== POST /quote (all materials) =="
curl -s -F "file=@examples/flange_mm.forma" "$BASE/quote?all_materials=true"; echo

echo "== POST /quote/script (JSON Forma-Pipe) =="
curl -s -X POST -H "Content-Type: application/json" \
  --data @examples/sample-script.json "$BASE/quote/script"; echo

echo "== POST /quote (bad material, expect 400) =="
curl -s -F "file=@examples/flange_mm.forma" -F "material=Unobtainium" "$BASE/quote"; echo
