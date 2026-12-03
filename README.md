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
bash scripts/deploy_checkpoint2.sh              # builds and deploys 3 helpers + Coordinator to Cloud Run
bash scripts/test_checkpoint2.sh https://<coordinator-url>
```
Each helper serves its Agent Card at `/.well-known/agent-card.json` and speaks A2A (JSON-RPC 2.0:
`message/send`, `message/stream`, `tasks/get`) at `/a2a`. The protocol layer is in `common/a2a.py`.
## Measurements
## Where AI helped
## Teardown
GOOGLE_GENAI_USE_VERTEXAI=TRUE
GOOGLE_CLOUD_PROJECT=info520-capstone-dc
GOOGLE_CLOUD_LOCATION=us-central1
