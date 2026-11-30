import json
import os
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from google.adk.agents import LlmAgent
from pydantic import BaseModel


def _default_campus_data_path() -> Path:
    container_path = Path("/app/data/campus_data.json")
    if container_path.exists():
        return container_path
    parents = Path(__file__).resolve().parents
    if len(parents) > 2:
        return parents[2] / "data" / "campus_data.json"
    return Path("data/campus_data.json")


DATA_PATH = Path(os.getenv("CAMPUS_DATA_PATH") or _default_campus_data_path())
MODEL_NAME = os.getenv("ADK_MODEL", "gemini-2.5-flash")

library_events_agent = LlmAgent(
    name="library_events_helper_agent",
    model=MODEL_NAME,
    description="Answers library operating hours, study room availability, and campus events.",
    instruction=(
        "You are the Campus Library & Events Helper Agent. Answer questions about "
        "library hours, study rooms, and campus events using the campus dataset. "
        "Never ask for or output student IDs or SSNs."
    ),
)

app = FastAPI(title="Library & Events Helper Agent")


class A2ARequest(BaseModel):
    prompt: str
    context: dict[str, Any] = {}


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "agent": library_events_agent.name}


@app.get("/.well-known/agent-card.json")
def agent_card() -> dict[str, Any]:
    public_url = os.getenv("SERVICE_URL", "http://127.0.0.1:8093")
    return {
        "name": library_events_agent.name,
        "description": library_events_agent.description,
        "url": f"{public_url}/a2a",
        "protocolVersion": "0.2.5",
        "capabilities": {"streaming": False, "pushNotifications": False},
        "skills": [
            {
                "id": "library-hours",
                "name": "Library Operating Hours",
                "description": "Returns hours for Alder Memorial Library and Northgate Science & Media Commons.",
            },
            {
                "id": "library-rooms-events",
                "name": "Study Rooms & Campus Events",
                "description": "Lists study rooms, capacities, amenities, and upcoming library/campus events.",
            },
        ],
    }


@app.post("/a2a")
def handle_a2a(req: A2ARequest) -> dict[str, Any]:
    data = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    q = req.prompt.lower()

    rooms = data.get("library_rooms", [])
    if "room" in q or "study" in q or "booth" in q:
        matched_rooms = rooms
    else:
        matched_rooms = rooms

    events = data.get("campus_events", [])

    return {
        "agent": library_events_agent.name,
        "prompt_received": req.prompt,
        "library_hours": data.get("library_hours", {}),
        "library_rooms": matched_rooms,
        "campus_events": events,
    }


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("PORT", "8080")))
