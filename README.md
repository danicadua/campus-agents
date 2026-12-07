# Campus Multi-Agent Support System

INFO 520 capstone (VCU, Fall 2026) by Danielle Cadua and Arsema Gebeyehu.

## Overview
A student types one request into a chat page, for example "Move my advising meeting and fix my Wi-Fi".
A Coordinator agent splits it, sends each part to a specialist helper agent over **A2A**, and the helpers
use **MCP** tools to act: book an advising slot, open an IT ticket. The answers are joined, checked by a
safety rule and streamed back to the browser. Everything runs on Google Cloud Run and uses fake campus data only.

## Architecture

| Service (Cloud Run) | Code | Role | Talks to |
|---|---|---|---|
| `coordinator` | `coordinator/server.py`, `web/index.html` | Chat app backend: safety rule, reads Agent Cards, routes by skill tags, calls helpers in parallel, streams replies (SSE) | Helpers over A2A |
| `advising-agent` | `agents/advising/agent.py` | ADK + Gemini; lists and books advising slots | Calendar MCP |
| `it-help-agent` | `agents/it_help/agent.py` | ADK + Gemini; IT tips from `data/it_issues.json`, creates and checks tickets | Tickets MCP |
| `library-agent` | `agents/library_events/agent.py` | ADK + Gemini; library hours, study rooms, events from `data/campus_data.json` | (no MCP) |
| `calendar-mcp` | `mcp/calendar/server.py` | MCP tools `list_slots`, `book_slot` (slots kept in memory, so max 1 instance) | — |
| `mcp-tickets` | `mcp/tickets/server.py` | MCP tools `create_ticket`, `get_ticket_status` | Firestore |

- **A2A between agents:** JSON-RPC 2.0 over HTTPS, protocol version 0.3.0, written by hand in `common/a2a.py`
  (`message/send`, `message/stream`, `tasks/get`). Each helper serves its Agent Card at
  `/.well-known/agent-card.json` and the RPC endpoint at `/a2a`.
- **MCP between an agent and its tools:** streamable HTTP at `/mcp`, built with the `mcp` Python SDK; the
  helpers connect through ADK's `McpToolset`.
- **Model:** `gemini-3.5-flash` on Vertex AI (`GOOGLE_CLOUD_LOCATION=global`), with retries on 429/503.
- Diagrams and real message samples: see the report and `docs/message-samples/`.

## Setup
Python 3.11+ and the Google Cloud CLI (`gcloud`).
```bash
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt          # versions pinned (google-adk 2.15.1, mcp 2.3.0)
cp .env.example .env                     # then set GOOGLE_CLOUD_PROJECT=info520-capstone-dc
gcloud config set project info520-capstone-dc
```
`.env` holds:
```
GOOGLE_GENAI_USE_VERTEXAI=TRUE
GOOGLE_CLOUD_PROJECT=info520-capstone-dc
GOOGLE_CLOUD_LOCATION=global
```
No API keys are needed or stored: Gemini is called through Vertex AI with Google credentials.

## Run locally
```bash
source venv/bin/activate
gcloud auth application-default login          # Gemini on Vertex AI
export TICKETS_MCP_URL=https://<tickets-mcp-service-url>/mcp
bash scripts/run_local.sh                       # helpers on :8091-8093, Coordinator + chat app on :8080
bash scripts/test_checkpoint2.sh http://127.0.0.1:8080
```
Open http://127.0.0.1:8080 and try the three demo requests:
1. "Move my advising meeting and fix my Wi-Fi" (Advising + IT help in parallel)
2. "What are the library hours on Saturday?" (Library)
3. A request with an SSN or a grade change (blocked by the safety rule)

## Deploy
Run from Cloud Shell in the repo root:
```bash
bash scripts/deploy_secure.sh                   # service accounts, IAM, builds and deploys everything (private helpers)
bash scripts/test_checkpoint3.sh                # outside calls refused + demo works + safety rule
```
Each helper serves its Agent Card at `/.well-known/agent-card.json` and speaks A2A (JSON-RPC 2.0:
`message/send`, `message/stream`, `tasks/get`) at `/a2a`. The protocol layer is in `common/a2a.py`.

## Security
- Each service runs as its own service account with only the roles it needs (see `scripts/deploy_secure.sh`).
- Helpers and MCP servers are private (`--no-allow-unauthenticated`). Cloud Run checks a Google ID token
  and `roles/run.invoker`: only the Coordinator may call the helpers, only the Advising agent may call
  the Calendar MCP server, only the IT agent may call the Tickets MCP server.
- Callers fetch ID tokens from the metadata server (`common/gcp_auth.py`).
- All traffic is HTTPS (Cloud Run URLs are HTTPS only).
- Safety rule in the Coordinator blocks SSNs, student IDs, and grade/money/health actions on the way in and out.

## Failure handling
- **Slow helper:** the Coordinator waits at most `HELPER_TIMEOUT_S` (90 s) per helper, then returns the parts
  that finished. Test it with `SIMULATE_DELAY_SEC` on the Advising agent.
- **Dead tool:** if the Tickets MCP server is down, the IT agent reports it instead of failing silently.
- **Bad message:** malformed JSON-RPC gets a standard error code (`-32700` parse error, `-32600` invalid request,
  `-32601` method not found, `-32602` invalid params, `-32001` task not found).
- **Retries:** Gemini calls retry up to 4 times on 429/503; A2A calls (Agent Card fetch, `message/send`, `message/stream`) retry once on connect errors or 502/503/504.

## Measurements
20 runs of "Move my advising meeting and fix my Wi-Fi", all successful (`scripts/measure_hops.py`).
Full table: `docs/measurements/summary.md`; raw data: `docs/measurements/runs.csv`.

| Hop | Average (ms) | Slowest (ms) |
|---|---:|---:|
| Browser → Coordinator → browser (end to end) | 8,544 | 34,053 |
| Coordinator → Advising (A2A round trip) | 6,201 | 33,983 |
| Advising → Calendar MCP `book_slot` | 36 | 46 |
| Coordinator → IT help (A2A round trip) | 6,581 | 29,757 |
| IT help → Tickets MCP `create_ticket` | 90 | 150 |
| Network, auth and Cloud Run overhead per helper | 41–42 | 63–66 |

Almost all the time is Gemini inside the helpers; MCP calls and the network add well under 0.2 s.

## Where AI tools helped
- Claude (Anthropic) helped draft this README and the report text, and reviewed the repo before submission.
- Every AI suggestion was read and tested before it was committed. No real credentials or student data were given to any AI tool.

## Citations
- A2A Protocol specification (v0.3.0): https://a2a-protocol.org/latest/specification/
- Model Context Protocol specification: https://modelcontextprotocol.io/specification
- JSON-RPC 2.0 specification: https://www.jsonrpc.org/specification
- Google Agent Development Kit (ADK) docs: https://google.github.io/adk-docs/
- Cloud Run service-to-service authentication: https://cloud.google.com/run/docs/authenticating/service-to-service

## Teardown
Keep min instances at 0 until demo day. After grading:
```bash
for s in coordinator advising-agent it-help-agent library-agent calendar-mcp mcp-tickets; do
  gcloud run services delete "$s" --region us-central1 --quiet
done
gcloud projects delete info520-capstone-dc     # removes everything, including Firestore and service accounts
```
