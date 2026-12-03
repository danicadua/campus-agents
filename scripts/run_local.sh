#!/usr/bin/env bash
# Run the 3 helpers + Coordinator on your laptop (Ctrl+C stops all).
#   source venv/bin/activate && bash scripts/run_local.sh
# Needs: gcloud auth application-default login (for Gemini on Vertex AI)
# and TICKETS_MCP_URL set to the deployed Tickets MCP (…/mcp) unless it runs locally on :8082.
set -euo pipefail
cd "$(dirname "$0")/.."
export PYTHONPATH="$PWD"
[ -f .env ] && set -a && . ./.env && set +a
export GOOGLE_GENAI_USE_VERTEXAI="${GOOGLE_GENAI_USE_VERTEXAI:-TRUE}"
export GOOGLE_CLOUD_PROJECT="${GOOGLE_CLOUD_PROJECT:-info520-capstone-dc}"
export GOOGLE_CLOUD_LOCATION="${GOOGLE_CLOUD_LOCATION:-us-central1}"

trap 'kill 0' EXIT
PORT=8091 python agents/advising/agent.py &
PORT=8092 python agents/it_help/agent.py &
PORT=8093 python agents/library_events/agent.py &
sleep 4
PORT=8080 python coordinator/server.py &
echo "Chat app: http://127.0.0.1:8080   Test: bash scripts/test_checkpoint2.sh http://127.0.0.1:8080"
wait
