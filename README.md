# Campus Multi-Agent Support System

## Overview
## Architecture
## Run locally
```bash
source venv/bin/activate
gcloud auth application-default login          # Gemini on Vertex AI
export TICKETS_MCP_URL=https://<tickets-mcp-service-url>/mcp
bash scripts/run_local.sh                       # helpers on :8091-8093, Coordinator + chat app on :8080
bash scripts/test_checkpoint2.sh http://127.0.0.1:8080
```
## Deploy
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

## Measurements
## Where AI helped
## Teardown
GOOGLE_GENAI_USE_VERTEXAI=TRUE
GOOGLE_CLOUD_PROJECT=info520-capstone-dc
GOOGLE_CLOUD_LOCATION=us-central1
