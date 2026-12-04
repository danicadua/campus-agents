#!/usr/bin/env bash
# Checkpoint 2: deploy the 3 helper agents and the Coordinator to Cloud Run.
# Run from the repo root on your laptop (needs gcloud logged in):
#   bash scripts/deploy_checkpoint2.sh
# Re-run it any time; it updates the services in place.
#
# AFTER CHECKPOINT 3 DO NOT USE THIS: it makes the helpers public again.
# Use scripts/deploy_secure.sh instead.
#
# Helpers are public for now (--allow-unauthenticated). Checkpoint 3 locks them down.
set -euo pipefail

PROJECT="${PROJECT:-info520-capstone-dc}"
REGION="${REGION:-us-central1}"
AR_REPO="${AR_REPO:-campus}"
ADK_MODEL="${ADK_MODEL:-gemini-3.5-flash}"   # Gemini model the helpers use
GENAI_LOCATION="${GENAI_LOCATION:-global}"     # Gemini 3.x is served from the global endpoint, not us-central1
TAG="$(date +%Y%m%d-%H%M%S)"
IMAGE_BASE="${REGION}-docker.pkg.dev/${PROJECT}/${AR_REPO}"

gcloud config set project "$PROJECT" >/dev/null
gcloud config set run/region "$REGION" >/dev/null

url_of() { gcloud run services describe "$1" --region "$REGION" --format='value(status.url)' 2>/dev/null || true; }

# MCP server URLs (already deployed at Checkpoint 1)
CALENDAR_MCP_URL="${CALENDAR_MCP_URL:-$(url_of calendar-mcp)/mcp}"
if [ -z "${TICKETS_MCP_URL:-}" ]; then
  TICKETS_SERVICE="$(gcloud run services list --region "$REGION" --format='value(metadata.name)' | grep -i ticket | head -n1 || true)"
  if [ -z "$TICKETS_SERVICE" ]; then
    echo "Could not find the Tickets MCP service. Run again with TICKETS_MCP_URL=https://.../mcp" >&2
    exit 1
  fi
  TICKETS_MCP_URL="$(url_of "$TICKETS_SERVICE")/mcp"
fi
echo "Calendar MCP: $CALENDAR_MCP_URL"
echo "Tickets MCP:  $TICKETS_MCP_URL"

# One-time setup (safe to repeat)
gcloud artifacts repositories describe "$AR_REPO" --location "$REGION" >/dev/null 2>&1 || \
  gcloud artifacts repositories create "$AR_REPO" --repository-format=docker --location "$REGION" \
    --description="Campus multi-agent images"

PROJECT_NUMBER="$(gcloud projects describe "$PROJECT" --format='value(projectNumber)')"
RUNTIME_SA="${PROJECT_NUMBER}-compute@developer.gserviceaccount.com"
# Helpers call Gemini on Vertex AI. (Checkpoint 3 replaces this with one service account per agent.)
gcloud projects add-iam-policy-binding "$PROJECT" --member="serviceAccount:${RUNTIME_SA}" \
  --role="roles/aiplatform.user" --condition=None >/dev/null

COMMON_ENV="ADK_MODEL=${ADK_MODEL},GOOGLE_GENAI_USE_VERTEXAI=TRUE,GOOGLE_CLOUD_PROJECT=${PROJECT},GOOGLE_CLOUD_LOCATION=${GENAI_LOCATION}"

build() {  # build <service-name> <dockerfile>
  local image="${IMAGE_BASE}/$1:${TAG}"
  echo ">>> Building $1" >&2
  gcloud builds submit --config cloudbuild.yaml \
    --substitutions="_DOCKERFILE=$2,_IMAGE=${image}" . >&2
  echo "$image"
}

deploy() {  # deploy <service-name> <image> <env-vars>
  echo ">>> Deploying $1"
  gcloud run deploy "$1" --image "$2" --region "$REGION" \
    --allow-unauthenticated --memory 1Gi --cpu 1 --timeout 300 \
    --min-instances 0 --max-instances 3 \
    --set-env-vars "$3"
}

IMG="$(build advising-agent agents/advising/Dockerfile)"
deploy advising-agent "$IMG" "${COMMON_ENV},CALENDAR_MCP_URL=${CALENDAR_MCP_URL}"

IMG="$(build it-help-agent agents/it_help/Dockerfile)"
deploy it-help-agent "$IMG" "${COMMON_ENV},TICKETS_MCP_URL=${TICKETS_MCP_URL}"

IMG="$(build library-agent agents/library_events/Dockerfile)"
deploy library-agent "$IMG" "${COMMON_ENV}"

ADVISING_URL="$(url_of advising-agent)"
IT_URL="$(url_of it-help-agent)"
LIBRARY_URL="$(url_of library-agent)"

IMG="$(build coordinator coordinator/Dockerfile)"
deploy coordinator "$IMG" "ADVISING_AGENT_URL=${ADVISING_URL},IT_HELP_AGENT_URL=${IT_URL},LIBRARY_AGENT_URL=${LIBRARY_URL}"
COORD_URL="$(url_of coordinator)"

cat <<EOF

Done.
  Advising agent card: ${ADVISING_URL}/.well-known/agent-card.json
  IT help agent card:  ${IT_URL}/.well-known/agent-card.json
  Library agent card:  ${LIBRARY_URL}/.well-known/agent-card.json
  Coordinator agents:  ${COORD_URL}/agents
  Chat app:            ${COORD_URL}

Checkpoint 2 test:  bash scripts/test_checkpoint2.sh ${COORD_URL}
EOF
