#!/usr/bin/env bash
# Save real A2A and MCP request/response JSON for the one-page message log.
#   bash scripts/capture_messages.sh        (Cloud Shell, from the repo root)
#
# The helpers and MCP servers are private, so this calls them with YOUR identity token
# (your account is a project owner, so it has run.invoker). The token is only sent in
# headers and never written to disk.
#
# Uses the Library agent for A2A (no side effects) and read-only MCP calls
# (tools/list, list_slots), so it doesn't book slots or open tickets.
# Output: docs/message-samples/*.json (pretty-printed) and *.sse (raw streams).
set -uo pipefail
REGION="${REGION:-us-central1}"
OUT="docs/message-samples"
mkdir -p "$OUT"
url_of() { gcloud run services describe "$1" --region "$REGION" --format='value(status.url)'; }
TOKEN="$(gcloud auth print-identity-token)"
LIB="$(url_of library-agent)"
CAL="$(url_of calendar-mcp)"
TKT="$(url_of mcp-tickets)"

pretty() {  # pretty <file>: JSON -> pretty JSON in place; SSE "data:" lines -> JSON array
  python3 - "$1" <<'PY'
import json, sys
path = sys.argv[1]
raw = open(path, encoding="utf-8").read().strip()
try:
    obj = json.loads(raw)
except json.JSONDecodeError:
    msgs = [json.loads(l[5:].strip()) for l in raw.splitlines() if l.startswith("data:")]
    obj = msgs[0] if len(msgs) == 1 else msgs
open(path, "w", encoding="utf-8").write(json.dumps(obj, indent=2) + "\n")
PY
}

post() {  # post <name> <url> <json-body> [extra curl args...]  -> saves request, response, headers
  local name="$1" url="$2" body="$3"; shift 3
  printf '%s\n' "$body" > "$OUT/$name.request.json"; pretty "$OUT/$name.request.json"
  curl -s -D "$OUT/$name.headers.txt" -o "$OUT/$name.response.json" \
    -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" "$@" \
    --data-binary "$body" "$url"
  pretty "$OUT/$name.response.json" 2>/dev/null || true
  echo "  saved $name ($(wc -c < "$OUT/$name.request.json") B request, $(wc -c < "$OUT/$name.response.json") B response)"
}

echo "== A2A (Coordinator -> Library agent)"
curl -s -H "Authorization: Bearer $TOKEN" "$LIB/.well-known/agent-card.json" > "$OUT/a2a-agent-card.json"
pretty "$OUT/a2a-agent-card.json"; echo "  saved a2a-agent-card"

MSG='{"kind":"message","messageId":"msg-sample-1","role":"user","parts":[{"kind":"text","text":"What are the library hours on Saturday?"}]}'
post a2a-message-send "$LIB/a2a" "{\"jsonrpc\":\"2.0\",\"id\":\"req-1\",\"method\":\"message/send\",\"params\":{\"message\":$MSG}}"
TASK_ID="$(python3 -c "import json;print(json.load(open('$OUT/a2a-message-send.response.json'))['result']['id'])" 2>/dev/null || echo none)"
post a2a-tasks-get "$LIB/a2a" "{\"jsonrpc\":\"2.0\",\"id\":\"req-2\",\"method\":\"tasks/get\",\"params\":{\"id\":\"$TASK_ID\"}}"

MSG2='{"kind":"message","messageId":"msg-sample-2","role":"user","parts":[{"kind":"text","text":"Is there a study room for 4 people?"}]}'
printf '%s\n' "{\"jsonrpc\":\"2.0\",\"id\":\"req-3\",\"method\":\"message/stream\",\"params\":{\"message\":$MSG2}}" > "$OUT/a2a-message-stream.request.json"
curl -sN -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" -H "Accept: text/event-stream" \
  --data-binary @"$OUT/a2a-message-stream.request.json" "$LIB/a2a" > "$OUT/a2a-message-stream.response.sse"
pretty "$OUT/a2a-message-stream.request.json"
echo "  saved a2a-message-stream ($(grep -c '^data:' "$OUT/a2a-message-stream.response.sse") streamed events)"

mcp_session() {  # mcp_session <prefix> <base-url> ; leaves SID and PV set
  local prefix="$1" base="$2"
  post "$prefix-initialize" "$base/mcp" \
    '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"message-log-capture","version":"1.0"}}}' \
    -H "Accept: application/json, text/event-stream"
  SID="$(grep -i '^mcp-session-id:' "$OUT/$prefix-initialize.headers.txt" | awk '{print $2}' | tr -d '\r')"
  PV="$(python3 -c "import json;print(json.load(open('$OUT/$prefix-initialize.response.json'))['result']['protocolVersion'])" 2>/dev/null || echo 2025-06-18)"
  SESSION_ARGS=(-H "Accept: application/json, text/event-stream" -H "MCP-Protocol-Version: $PV")
  [ -n "$SID" ] && SESSION_ARGS+=(-H "Mcp-Session-Id: $SID")
  curl -s -o /dev/null -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" "${SESSION_ARGS[@]}" \
    --data-binary '{"jsonrpc":"2.0","method":"notifications/initialized"}' "$base/mcp"
}

echo "== MCP (Advising agent -> Calendar MCP server)"
mcp_session mcp-calendar "$CAL"
post mcp-calendar-tools-list "$CAL/mcp" '{"jsonrpc":"2.0","id":2,"method":"tools/list"}' "${SESSION_ARGS[@]}"
post mcp-calendar-tools-call "$CAL/mcp" \
  '{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"list_slots","arguments":{"day":"Tuesday"}}}' "${SESSION_ARGS[@]}"

echo "== MCP (IT agent -> Tickets MCP server)"
mcp_session mcp-tickets "$TKT"
post mcp-tickets-tools-list "$TKT/mcp" '{"jsonrpc":"2.0","id":2,"method":"tools/list"}' "${SESSION_ARGS[@]}"

rm -f "$OUT"/*.headers.txt
echo
echo "Saved to $OUT/. Note how each response's \"id\" matches its request's \"id\" (JSON-RPC)."
