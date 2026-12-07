#!/usr/bin/env bash
# Checkpoint 3: secure deploy. Use this instead of deploy_checkpoint2.sh from now on.
#   bash scripts/deploy_secure.sh
#
# What it sets up:
#   - One service account per service, each with only the roles it needs:
#       coordinator-sa      no project roles; may invoke the 3 helpers
#       advising-agent-sa   Vertex AI user (Gemini); may invoke calendar-mcp
#       it-help-agent-sa    Vertex AI user (Gemini); may invoke mcp-tickets
#       library-agent-sa    Vertex AI user (Gemini)
#       calendar-mcp-sa     no roles (fake slots live in memory)
#       tickets-mcp-sa      Firestore user (saves tickets)
#   - Helpers and MCP servers are private (--no-allow-unauthenticated): Cloud Run
#     rejects any request without a valid Google ID token from an allowed caller.
#   - Only the Coordinator (chat app) stays public.
#   - Callers attach ID tokens (USE_ID_TOKENS=1, see common/gcp_auth.py).
#   - All Cloud Run URLs are HTTPS; Cloud Run does not serve plain HTTP.
#
# Safe to re-run.
set -euo pipefail

PROJECT="${PROJECT:-info520-capstone-dc}"
REGION="${REGION:-us-central1}"
AR_REPO="${AR_REPO:-campus}"
ADK_MODEL="${ADK_MODEL:-gemini-3.5-flash}"
GENAI_LOCATION="${GENAI_LOCATION:-global}"
CALENDAR_SERVICE="${CALENDAR_SERVICE:-calendar-mcp}"
TICKETS_SERVICE="${TICKETS_SERVICE:-mcp-tickets}"
TAG="$(date +%Y%m%d-%H%M%S)"
IMAGE_BASE="${REGION}-docker.pkg.dev/${PROJECT}/${AR_REPO}"

gcloud config set project "$PROJECT" >/dev/null
gcloud config set run/region "$REGION" >/dev/null

sa() { echo "$1@${PROJECT}.iam.gserviceaccount.com"; }
url_of() { gcloud run services describe "$1" --region "$REGION" --format='value(status.url)'; }
step() { echo; echo "=== $*"; }

# ---------------------------------------------------------------------------
step "1. Service accounts"
for name in coordinator-sa advising-agent-sa it-help-agent-sa library-agent-sa calendar-mcp-sa tickets-mcp-sa; do
  if gcloud iam service-accounts describe "$(sa "$name")" >/dev/null 2>&1; then
    echo "exists: $name"
  else
    gcloud iam service-accounts create "$name" --display-name="Campus agents: $name"
  fi
done
sleep 10  # new service accounts take a moment to be usable in IAM policies

# ---------------------------------------------------------------------------
step "2. Project roles (least privilege)"
for name in advising-agent-sa it-help-agent-sa library-agent-sa; do
  gcloud projects add-iam-policy-binding "$PROJECT" --member="serviceAccount:$(sa "$name")" \
    --role="roles/aiplatform.user" --condition=None >/dev/null
  echo "roles/aiplatform.user -> $name"
done
gcloud projects add-iam-policy-binding "$PROJECT" --member="serviceAccount:$(sa tickets-mcp-sa)" \
  --role="roles/datastore.user" --condition=None >/dev/null
echo "roles/datastore.user  -> tickets-mcp-sa"

# ---------------------------------------------------------------------------
step "3. MCP servers: own service account, only their helper may call them"
# One instance only: the fake calendar keeps bookings in memory, so two copies would disagree.
gcloud run services update "$CALENDAR_SERVICE" --region "$REGION" --service-account "$(sa calendar-mcp-sa)" --max-instances 1 --quiet
gcloud run services update "$TICKETS_SERVICE" --region "$REGION" --service-account "$(sa tickets-mcp-sa)" --quiet
gcloud run services add-iam-policy-binding "$CALENDAR_SERVICE" --region "$REGION" \
  --member="serviceAccount:$(sa advising-agent-sa)" --role=roles/run.invoker >/dev/null
gcloud run services add-iam-policy-binding "$TICKETS_SERVICE" --region "$REGION" \
  --member="serviceAccount:$(sa it-help-agent-sa)" --role=roles/run.invoker >/dev/null
echo "advising-agent-sa may invoke $CALENDAR_SERVICE; it-help-agent-sa may invoke $TICKETS_SERVICE"
CALENDAR_MCP_URL="$(url_of "$CALENDAR_SERVICE")/mcp"
TICKETS_MCP_URL="$(url_of "$TICKETS_SERVICE")/mcp"

# ---------------------------------------------------------------------------
build() {  # build <service-name> <dockerfile>  -> prints image
  local image="${IMAGE_BASE}/$1:${TAG}"
  echo ">>> Building $1" >&2
  gcloud builds submit --config cloudbuild.yaml --substitutions="_DOCKERFILE=$2,_IMAGE=${image}" . >&2
  echo "$image"
}

deploy_private() {  # deploy_private <service> <image> <service-account> <env>
  echo ">>> Deploying $1 (private, runs as $3)"
  gcloud run deploy "$1" --image "$2" --region "$REGION" \
    --no-allow-unauthenticated --service-account "$(sa "$3")" \
    --memory 1Gi --cpu 1 --timeout 300 --min-instances 0 --max-instances 3 \
    --set-env-vars "$4"
}

HELPER_ENV="USE_ID_TOKENS=1,ADK_MODEL=${ADK_MODEL},GOOGLE_GENAI_USE_VERTEXAI=TRUE,GOOGLE_CLOUD_PROJECT=${PROJECT},GOOGLE_CLOUD_LOCATION=${GENAI_LOCATION}"

step "4. Helpers: build and deploy as private services"
IMG="$(build advising-agent agents/advising/Dockerfile)"
deploy_private advising-agent "$IMG" advising-agent-sa "${HELPER_ENV},CALENDAR_MCP_URL=${CALENDAR_MCP_URL}"
IMG="$(build it-help-agent agents/it_help/Dockerfile)"
deploy_private it-help-agent "$IMG" it-help-agent-sa "${HELPER_ENV},TICKETS_MCP_URL=${TICKETS_MCP_URL}"
IMG="$(build library-agent agents/library_events/Dockerfile)"
deploy_private library-agent "$IMG" library-agent-sa "${HELPER_ENV}"

step "5. Only the Coordinator may invoke the helpers"
for svc in advising-agent it-help-agent library-agent; do
  gcloud run services add-iam-policy-binding "$svc" --region "$REGION" \
    --member="serviceAccount:$(sa coordinator-sa)" --role=roles/run.invoker >/dev/null
  echo "coordinator-sa may invoke $svc"
done
ADVISING_URL="$(url_of advising-agent)"
IT_URL="$(url_of it-help-agent)"
LIBRARY_URL="$(url_of library-agent)"

step "6. Coordinator: own service account, sends ID tokens, stays public (chat app)"
IMG="$(build coordinator coordinator/Dockerfile)"
gcloud run deploy coordinator --image "$IMG" --region "$REGION" \
  --allow-unauthenticated --service-account "$(sa coordinator-sa)" \
  --memory 512Mi --cpu 1 --timeout 300 --min-instances 0 --max-instances 3 \
  --set-env-vars "USE_ID_TOKENS=1,ADVISING_AGENT_URL=${ADVISING_URL},IT_HELP_AGENT_URL=${IT_URL},LIBRARY_AGENT_URL=${LIBRARY_URL}"
COORD_URL="$(url_of coordinator)"

# ---------------------------------------------------------------------------
step "7. Remove public access from helpers and MCP servers"
for svc in advising-agent it-help-agent library-agent "$CALENDAR_SERVICE" "$TICKETS_SERVICE"; do
  # A service deployed with "Allow public access" may have the invoker IAM check turned off,
  # which skips IAM entirely. Turn it back on so Cloud Run checks ID tokens + run.invoker.
  gcloud run services update "$svc" --region "$REGION" --invoker-iam-check --quiet >/dev/null
  if gcloud run services remove-iam-policy-binding "$svc" --region "$REGION" \
       --member=allUsers --role=roles/run.invoker >/dev/null 2>&1; then
    echo "removed public access: $svc"
  else
    echo "already private: $svc"
  fi
done

step "8. Drop the broad Checkpoint 2 grant from the default compute account"
PROJECT_NUMBER="$(gcloud projects describe "$PROJECT" --format='value(projectNumber)')"
gcloud projects remove-iam-policy-binding "$PROJECT" \
  --member="serviceAccount:${PROJECT_NUMBER}-compute@developer.gserviceaccount.com" \
  --role="roles/aiplatform.user" --condition=None >/dev/null 2>&1 \
  && echo "removed roles/aiplatform.user from the default compute account" \
  || echo "default compute account had no aiplatform.user grant"

cat <<EOF

Done. Chat app (public): ${COORD_URL}
Check it:  bash scripts/test_checkpoint3.sh
EOF
