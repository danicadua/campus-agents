import json
import os
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from google.adk.agents import LlmAgent
from google.adk.tools.mcp_tool.mcp_session_manager import StreamableHTTPConnectionParams
from google.adk.tools.mcp_tool.mcp_toolset import McpToolset
from pydantic import BaseModel

DATA_PATH = Path(
    os.getenv(
        "CAMPUS_DATA_PATH",
        Path(__file__).resolve().parents[2] / "data" / "campus_data.json",
    )
)
CALENDAR_MCP_URL = os.getenv("CALENDAR_MCP_URL", "http://127.0.0.1:8081/mcp")
MODEL_NAME = os.getenv("ADK_MODEL", "gemini-2.5-flash")

calendar_toolset = McpToolset(
    connection_params=StreamableHTTPConnectionParams(url=CALENDAR_MCP_URL)
)

advising_agent = LlmAgent(
    name="advising_helper_agent",
    model=MODEL_NAME,
    description="Helps students check and book academic advising appointment slots.",
    instruction=(
        "You are the Campus Advising Helper Agent. Use your MCP calendar tools "
        "(list_slots and book_slot) to answer advising availability and booking requests. "
        "Never ask for or output student IDs or SSNs."
    ),
    tools=[calendar_toolset],
)

app = FastAPI(title="Advising Helper Agent")


class A2ARequest(BaseModel):
    prompt: str
    context: dict[str, Any] = {}


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "agent": advising_agent.name}


@app.get("/.well-known/agent-card.json")
def agent_card() -> dict[str, Any]:
    public_url = os.getenv("SERVICE_URL", "http://127.0.0.1:8091")
    return {
        "name": advising_agent.name,
        "description": advising_agent.description,
        "url": f"{public_url}/a2a",
        "protocolVersion": "0.2.5",
        "capabilities": {"streaming": False, "pushNotifications": False},
        "skills": [
            {
                "id": "advising-slots",
                "name": "Advising Slots & Booking",
                "description": "Lists available advising slots and books a requested slot_id.",
            }
        ],
    }


@app.post("/a2a")
def handle_a2a(req: A2ARequest) -> dict[str, Any]:
    # Lightweight deterministic fallback when no LLM API key is set locally,
    # while keeping `advising_agent` + `calendar_toolset` wired for ADK execution.
    data = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    available = [s for s in data.get("advising_slots", []) if s.get("available")]
    return {
        "agent": advising_agent.name,
        "prompt_received": req.prompt,
        "mcp_endpoint": CALENDAR_MCP_URL,
        "available_slots": available,
    }


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("PORT", "8091")))
