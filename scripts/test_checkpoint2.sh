#!/usr/bin/env bash
# Checkpoint 2 "done when" test: the combined request returns a booked slot and a ticket number.
#   bash scripts/test_checkpoint2.sh https://coordinator-xxxx.us-central1.run.app
#   bash scripts/test_checkpoint2.sh http://127.0.0.1:8080        (local)
set -uo pipefail
COORD="${1:?usage: test_checkpoint2.sh <coordinator-url>}"
MSG="Move my advising meeting and fix my Wi-Fi"

echo "== Agent Cards the Coordinator discovered"
curl -s "$COORD/agents"; echo; echo

echo "== Streaming: $MSG"
OUT="$(curl -sN --max-time 180 -G "$COORD/chat/stream" --data-urlencode "message=$MSG" | tee /dev/stderr)"
echo
FINAL="$(printf '%s\n' "$OUT" | grep '"type": "final"' | sed 's/^data: //')"
python3 - "$FINAL" <<'PY'
import json, sys
raw = sys.argv[1]
if not raw:
    sys.exit("FAIL: no final event")
final = json.loads(raw)
h = final["helpers"]
booking = (h.get("advising") or {}).get("data", {}).get("booking")
ticket = (h.get("it_help") or {}).get("data", {}).get("ticket")
print("\nReply:\n" + final["reply"])
print("\nBooked slot:", booking)
print("Ticket:     ", ticket)
for k, v in h.items():
    print(f"  {k:15} {v['state']:10} {v['latency_ms']} ms")
ok = bool(booking and booking.get("id")) and bool(ticket and ticket.get("ticket_id"))
print("\nCHECKPOINT 2:", "PASS" if ok else "FAIL")
PY
