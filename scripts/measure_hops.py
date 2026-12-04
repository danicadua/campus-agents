#!/usr/bin/env python3
"""Dec 5 measurements: send N combined requests and build a per-hop latency table.

Run in Cloud Shell from the repo root (needs gcloud; Python standard library only):
    python3 scripts/measure_hops.py              # 20 runs
    python3 scripts/measure_hops.py --runs 5     # quick try

Each run sends "Move my advising meeting and fix my Wi-Fi" through the public chat
endpoint. The final reply carries, for each helper:
  - the Coordinator's A2A round-trip time and the A2A message sizes/counts on the wire
  - the helper's own time, split into MCP tool calls and the rest (mostly Gemini)
so every hop can be measured from outside without reading logs.

The Calendar MCP server keeps bookings in memory and has 5 open slots, so the script
restarts it before every batch of 4 runs and sends one unrecorded warm-up request.

Output: docs/measurements/runs.csv (one row per run) and docs/measurements/summary.md.
"""

import argparse
import csv
import json
import statistics
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

MESSAGE = "Move my advising meeting and fix my Wi-Fi"
REGION = "us-central1"
HELPERS = {"advising": "Advising", "it_help": "IT help"}
TOOLS = {"advising": ["list_slots", "book_slot"], "it_help": ["create_ticket", "get_ticket_status"]}


def gcloud(*args: str) -> str:
    p = subprocess.run(["gcloud", *args], capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError(f"gcloud {' '.join(args[:4])} failed:\n{p.stderr.strip()}")
    return p.stdout.strip()


def service_url(name: str) -> str:
    return gcloud("run", "services", "describe", name, "--region", REGION, "--format=value(status.url)")


def reset_calendar() -> bool:
    print("  resetting calendar-mcp (fresh slots)...", flush=True)
    for attempt in (1, 2):
        try:
            gcloud("run", "services", "update", "calendar-mcp", "--region", REGION,
                   f"--update-env-vars=RESET_AT={int(time.time())}", "--quiet")
            return True
        except RuntimeError as exc:
            print(f"  reset attempt {attempt} failed:\n{exc}", flush=True)
            time.sleep(15)
    print("  continuing without a reset (later runs may find no open slot)", flush=True)
    return False


def run_once(coord: str) -> dict:
    url = f"{coord}/chat/stream?message={urllib.parse.quote(MESSAGE)}"
    t0 = time.perf_counter()
    events, sse_bytes = [], 0
    with urllib.request.urlopen(url, timeout=180) as resp:
        for raw in resp:
            sse_bytes += len(raw)
            line = raw.decode("utf-8").strip()
            if line.startswith("data: "):
                events.append(json.loads(line[6:]))
    wall_ms = (time.perf_counter() - t0) * 1000
    final = events[-1] if events else {}
    return {"wall_ms": wall_ms, "events": events, "sse_bytes": sse_bytes, "final": final}


def flatten(i: int, r: dict) -> dict:
    final = r["final"]
    helpers = final.get("helpers", {})
    row = {
        "run": i,
        "final_type": final.get("type"),
        "end_to_end_ms": round(r["wall_ms"], 1),
        "coordinator_total_ms": final.get("total_latency_ms"),
        "browser_sse_messages": len(r["events"]),
        "browser_sse_bytes": r["sse_bytes"],
    }
    for key in HELPERS:
        h = helpers.get(key) or {}
        a2a = h.get("a2a") or {}
        data = h.get("data") or {}
        t = data.get("timings") or {}
        row[f"{key}_state"] = h.get("state")
        row[f"{key}_a2a_ms"] = h.get("latency_ms")
        row[f"{key}_helper_ms"] = t.get("helper_ms")
        row[f"{key}_llm_ms"] = t.get("llm_and_other_ms")
        row[f"{key}_mcp_ms"] = t.get("mcp_ms")
        if h.get("latency_ms") is not None and t.get("helper_ms") is not None:
            row[f"{key}_overhead_ms"] = round(h["latency_ms"] - t["helper_ms"], 1)
        row[f"{key}_a2a_request_bytes"] = a2a.get("request_bytes")
        row[f"{key}_a2a_response_bytes"] = a2a.get("response_bytes")
        row[f"{key}_a2a_response_messages"] = a2a.get("response_messages")
        for call in t.get("mcp_calls", []):
            tool = call["tool"]
            row[f"mcp_{tool}_ms"] = call["ms"]
            row[f"mcp_{tool}_request_bytes"] = call["request_bytes"]
            row[f"mcp_{tool}_response_bytes"] = call["response_bytes"]
    row["booked_slot"] = ((helpers.get("advising") or {}).get("data") or {}).get("booking", {}).get("id")
    row["ticket_id"] = (((helpers.get("it_help") or {}).get("data") or {}).get("ticket") or {}).get("ticket_id")
    return row


def stats(rows: list[dict], col: str) -> tuple[str, str, int]:
    vals = [float(r[col]) for r in rows if r.get(col) not in (None, "")]
    if not vals:
        return "n/a", "n/a", 0
    return f"{statistics.mean(vals):,.0f}", f"{max(vals):,.0f}", len(vals)


def avg(rows: list[dict], col: str) -> str:
    vals = [float(r[col]) for r in rows if r.get(col) not in (None, "")]
    return f"{statistics.mean(vals):,.0f}" if vals else "n/a"


def summarize(rows: list[dict]) -> str:
    good = [r for r in rows if r["booked_slot"] and r["ticket_id"]]
    lines = [
        f"# Per-hop measurements ({len(rows)} runs, {len(good)} fully successful)",
        "",
        f'Request: "{MESSAGE}" sent to the public Coordinator; Advising and IT help run in parallel.',
        "",
        "## Latency per hop (ms)",
        "",
        "| Hop | Protocol | Average | Slowest | Runs |",
        "|---|---|---:|---:|---:|",
    ]

    def add(label: str, proto: str, col: str) -> None:
        a, m, n = stats(rows, col)
        lines.append(f"| {label} | {proto} | {a} | {m} | {n} |")

    add("Browser → Coordinator → browser (end to end)", "HTTPS + SSE", "end_to_end_ms")
    for key, name in HELPERS.items():
        add(f"Coordinator → {name} agent (round trip)", "A2A JSON-RPC", f"{key}_a2a_ms")
        add(f"  {name}: Gemini + agent logic", "Vertex AI", f"{key}_llm_ms")
        for tool in [t for t in TOOLS[key] if any(f"mcp_{t}_ms" in r for r in rows)]:
            add(f"  {name} → MCP tool `{tool}`", "MCP JSON-RPC", f"mcp_{tool}_ms")
        add(f"  {name}: network, auth and Cloud Run overhead", "", f"{key}_overhead_ms")

    lines += [
        "",
        "Overhead = Coordinator's A2A round trip minus the helper's own measured time "
        "(network, ID-token checks, Cloud Run routing, JSON encoding).",
        "",
        "## Message size and count per request (average)",
        "",
        "| Hop | Messages | Request bytes | Response bytes |",
        "|---|---:|---:|---:|",
        f"| Coordinator → browser (SSE events) | {avg(rows, 'browser_sse_messages')} | n/a | "
        f"{avg(rows, 'browser_sse_bytes')} |",
    ]
    for key, name in HELPERS.items():
        lines.append(f"| Coordinator ↔ {name} (A2A message/stream) | 1 request, "
                     f"{avg(rows, f'{key}_a2a_response_messages')} streamed replies | "
                     f"{avg(rows, f'{key}_a2a_request_bytes')} | {avg(rows, f'{key}_a2a_response_bytes')} |")
    tools = sorted({c[4:-3] for r in rows for c in r if c.startswith("mcp_") and c.endswith("_ms")})
    for tool in tools:
        lines.append(f"| MCP `tools/call` {tool} (arguments / result payload) | 1 + 1 | "
                     f"{avg(rows, f'mcp_{tool}_request_bytes')} | {avg(rows, f'mcp_{tool}_response_bytes')} |")
    lines += ["", "MCP sizes are the tool arguments and result as the agent sees them, without the "
              "JSON-RPC envelope (about 100 extra bytes each way; see docs/message-samples)."]
    return "\n".join(lines) + "\n"


def save_csv(rows: list[dict], out: Path) -> None:
    cols = sorted({c for r in rows for c in r}, key=lambda c: (c != "run", c))
    with open(out / "runs.csv", "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=cols)
        w.writeheader()
        w.writerows(rows)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=20)
    ap.add_argument("--batch", type=int, default=4, help="runs between calendar resets (5 open slots, 1 warm-up)")
    ap.add_argument("--pause", type=float, default=10.0, help="seconds between runs (eases Gemini 429s)")
    ap.add_argument("--out", default="docs/measurements")
    args = ap.parse_args()

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    coord = service_url("coordinator")
    print(f"Coordinator: {coord}\nRuns: {args.runs}\n", flush=True)
    rows: list[dict] = []
    while len(rows) < args.runs:
        reset_calendar()
        print("  warm-up request (not recorded)...", flush=True)
        try:
            run_once(coord)
        except Exception as exc:  # a cold start can fail once; the real runs follow
            print(f"  warm-up error: {exc}")
        for _ in range(min(args.batch, args.runs - len(rows))):
            i = len(rows) + 1
            try:
                row = flatten(i, run_once(coord))
            except Exception as exc:
                row = {"run": i, "final_type": f"error: {exc}"}
            rows.append(row)
            print(f"run {i:2}: {row.get('end_to_end_ms', '-'):>8} ms  slot={row.get('booked_slot')}  "
                  f"ticket={row.get('ticket_id')}", flush=True)
            save_csv(rows, out)
            time.sleep(args.pause)

    summary = summarize(rows)
    (out / "summary.md").write_text(summary)
    print("\n" + summary)
    print(f"Saved {out/'runs.csv'} and {out/'summary.md'}")


if __name__ == "__main__":
    sys.exit(main())
