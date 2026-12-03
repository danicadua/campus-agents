"""Library & events helper agent: ADK LlmAgent over the fake campus dataset, served over A2A.

Arsema's agent, moved onto the shared A2A layer (common/a2a.py).

Run locally (from the repo root):  python agents/library_events/agent.py   (port 8093)
"""

import json
import os
import sys
from pathlib import Path
from typing import Any

_HERE = Path(__file__).resolve()
if len(_HERE.parents) > 2:  # running from the repo (locally); in Docker PYTHONPATH=/app
    sys.path.insert(0, str(_HERE.parents[2]))  # repo root, for `common`

from fastapi import FastAPI
from google.adk.agents import LlmAgent

from common.a2a import build_agent_card, mount_a2a
from common.adk_bridge import GEMINI_RETRY_CONFIG, AdkTaskRunner


def _default_campus_data_path() -> Path:
    container_path = Path("/app/data/campus_data.json")
    if container_path.exists():
        return container_path
    return Path(__file__).resolve().parents[2] / "data" / "campus_data.json"


DATA_PATH = Path(os.getenv("CAMPUS_DATA_PATH") or _default_campus_data_path())
MODEL_NAME = os.getenv("ADK_MODEL", "gemini-3.5-flash")

root_agent = LlmAgent(
    name="library_events_helper_agent",
    model=MODEL_NAME,
    generate_content_config=GEMINI_RETRY_CONFIG,
    description="Answers library hours, study room availability, and campus events questions.",
    instruction=(
        "You are the Campus Library & Events Helper Agent. You are called by another agent, "
        "so you get one message and must answer without asking follow-up questions.\n"
        "The message ends with CAMPUS_DATA (JSON). Answer only from that data: library "
        "hours, study rooms (name, capacity, amenities) and campus events. If the data does "
        "not cover the question, say so.\n"
        "Reply in 2-4 short sentences. Never ask for or output student IDs or SSNs."
    ),
)

runner = AdkTaskRunner(root_agent, app_name="library_events_helper")


def _library_data() -> dict[str, Any]:
    data = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    return {k: data.get(k) for k in ("library_hours", "library_rooms", "campus_events")}


async def handle(text: str, ctx: dict[str, Any]):
    prompt = f"{text}\n\nCAMPUS_DATA:\n{json.dumps(_library_data())}"
    async for update in runner.run(prompt, ctx):
        yield update


def card(base_url: str) -> dict[str, Any]:
    return build_agent_card(
        name=root_agent.name,
        description=root_agent.description,
        url=f"{base_url}/a2a",
        streaming=True,
        skills=[
            {
                "id": "library-hours",
                "name": "Library hours",
                "description": "Hours for Alder Memorial Library and Northgate Science & Media Commons.",
                "tags": ["library", "hours"],
                "examples": ["When is the library open Saturday?"],
            },
            {
                "id": "library-rooms-events",
                "name": "Study rooms and campus events",
                "description": "Study rooms, capacities, amenities, and upcoming library and campus events.",
                "tags": ["study room", "room", "events"],
                "examples": ["Is there a study room for 4 people?"],
            },
        ],
    )


app = FastAPI(title="Library & Events Helper Agent")
mount_a2a(app, card, handle)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "agent": root_agent.name}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("PORT", "8093")))
