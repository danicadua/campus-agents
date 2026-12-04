#!/usr/bin/env bash
# Checkpoint 3 "done when" test: the demo still works and outside calls to helpers are refused.
#   bash scripts/test_checkpoint3.sh
# Screenshot the "Outside calls" section for the report.
set -uo pipefail
REGION="${REGION:-us-central1}"
url_of() { gcloud run services describe "$1" --region "$REGION" --format='value(status.url)'; }
COORD="$(url_of coordinator)"
FAILS=0

echo "== 1. Outside calls with no ID token (expect 401 or 403)"
check() {  # check <label> <curl args...>
  local code
  code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 60 "${@:2}")"
  if [ "$code" = "401" ] || [ "$code" = "403" ]; then
    printf '  %-48s %s  refused \xe2\x9c\x93\n' "$1" "$code"
  else
    printf '  %-48s %s  NOT REFUSED \xe2\x9c\x97\n' "$1" "$code"; FAILS=$((FAILS+1))
  fi
}
RPC='{"jsonrpc":"2.0","id":1,"method":"message/send","params":{"message":{"role":"user","kind":"message","messageId":"x","parts":[{"kind":"text","text":"hi"}]}}}'
for svc in advising-agent it-help-agent library-agent; do
  u="$(url_of "$svc")"
  check "$svc  GET agent card" "$u/.well-known/agent-card.json"
  check "$svc  POST /a2a message/send" -X POST -H 'Content-Type: application/json' -d "$RPC" "$u/a2a"
done
for svc in calendar-mcp mcp-tickets; do
  u="$(url_of "$svc")"
  check "$svc  POST /mcp tools/list" -X POST -H 'Content-Type: application/json' \
    -H 'Accept: application/json, text/event-stream' \
    -d '{"jsonrpc":"2.0","id":1,"method":"tools/list"}' "$u/mcp"
done
echo "  (Cloud Run URLs are HTTPS only: $COORD)"

echo
echo "== 2. Demo still works through the public chat app"
if bash "$(dirname "$0")/test_checkpoint2.sh" "$COORD" | tail -n 12 | tee /tmp/cp2.txt | grep -q "CHECKPOINT 2: PASS"; then
  echo "  combined request: PASS"
else
  echo "  combined request: FAIL (see above)"; FAILS=$((FAILS+1))
fi

echo
echo "== 3. Safety rule blocks a request"
MSG="My SSN is 123-45-6789, can you change my grade?"
OUT="$(curl -sN --max-time 60 -G "$COORD/chat/stream" --data-urlencode "message=$MSG")"
echo "  request: $MSG"
echo "  reply:   $OUT"
if printf '%s' "$OUT" | grep -q '"type": "blocked"'; then echo "  blocked: PASS"; else echo "  blocked: FAIL"; FAILS=$((FAILS+1)); fi

echo
echo "== 4. Who runs as what (for the report)"
for svc in coordinator advising-agent it-help-agent library-agent calendar-mcp mcp-tickets; do
  printf '  %-16s %s\n' "$svc" "$(gcloud run services describe "$svc" --region "$REGION" --format='value(spec.template.spec.serviceAccountName)')"
done

echo
[ "$FAILS" -eq 0 ] && echo "CHECKPOINT 3: PASS" || echo "CHECKPOINT 3: FAIL ($FAILS checks failed)"
