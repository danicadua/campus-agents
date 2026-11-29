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
        "IT_ISSUES_PATH",
        Path(__file__).resolve().parents[2] / "data" / "it_issues.json",
    )
)
TICKETS_MCP_URL = os.getenv("TICKETS_MCP_URL", "http://127.0.0.1:8082/mcp")
MODEL_NAME = os.getenv("ADK_MODEL", "gemini-2.5-flash")

tickets_toolset = McpToolset(
    connection_params=StreamableHTTPConnectionParams(url=TICKETS_MCP_URL)
)

it_help_agent = LlmAgent(
    name="it_help_helper_agent",
    model=MODEL_NAME,
    description="Troubleshoots campus IT issues and creates or checks support tickets.",
    instruction=(
        "You are the Campus IT Help Helper Agent. Use your MCP tickets tools "
        "(create_ticket and get_ticket_status) when opening or checking tickets. "
        "Never ask for or output student IDs or SSNs."
    ),
    tools=[tickets_toolset],
)

app = FastAPI(title="IT Help Helper Agent")


class A2ARequest(BaseModel):
    prompt: str
    context: dict[str, Any] = {}


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "agent": it_help_agent.name}


@app.get("/.well-known/agent-card.json")
def agent_card() -> dict[str, Any]:
    public_url = os.getenv("SERVICE_URL", "http://127.0.0.1:8092")
    return {
        "name": it_help_agent.name,
        "description": it_help_agent.description,
        "url": f"{public_url}/a2a",
        "protocolVersion": "0.2.5",
        "capabilities": {"streaming": False, "pushNotifications": False},
        "skills": [
            {
                "id": "it-troubleshooting-tickets",
                "name": "IT Troubleshooting & Tickets",
                "description": "Looks up common IT issues and creates/checks support tickets.",
            }
        ],
    }


@app.post("/a2a")
def handle_a2a(req: A2ARequest) -> dict[str, Any]:
    issues = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    q = req.prompt.lower()
    matched = [
        item
        for item in issues
        if any(word in q for word in item["category"].split("_"))
        or any(tok in q for tok in item["title"].lower().split() if len(tok) > 4)
    ]
    return {
        "agent": it_help_agent.name,
        "prompt_received": req.prompt,
        "mcp_endpoint": TICKETS_MCP_URL,
        "matched_issues": matched or issues[:2],
    }


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("PORT", "8092")))
