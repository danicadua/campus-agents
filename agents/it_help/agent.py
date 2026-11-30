import json
import os
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from google.adk.agents import LlmAgent
from google.adk.tools.mcp_tool.mcp_session_manager import StreamableHTTPConnectionParams
from google.adk.tools.mcp_tool.mcp_toolset import McpToolset
from pydantic import BaseModel


def _default_it_issues_path() -> Path:
    container_path = Path("/app/data/it_issues.json")
    if container_path.exists():
        return container_path
    parents = Path(__file__).resolve().parents
    if len(parents) > 2:
        return parents[2] / "data" / "it_issues.json"
    return Path("data/it_issues.json")


DATA_PATH = Path(os.getenv("IT_ISSUES_PATH") or _default_it_issues_path())
TICKETS_MCP_URL = os.getenv("TICKETS_MCP_URL", "http://127.0.0.1:8082/mcp")
MODEL_NAME = os.getenv("ADK_MODEL", "gemini-2.5-flash")

_tickets_toolset: McpToolset | None = None
_it_help_agent: LlmAgent | None = None


def get_tickets_toolset() -> McpToolset:
    global _tickets_toolset
    if _tickets_toolset is None:
        _tickets_toolset = McpToolset(
            connection_params=StreamableHTTPConnectionParams(url=TICKETS_MCP_URL)
        )
    return _tickets_toolset


def get_it_help_agent() -> LlmAgent:
    global _it_help_agent
    if _it_help_agent is None:
        _it_help_agent = LlmAgent(
            name="it_help_helper_agent",
            model=MODEL_NAME,
            description="Troubleshoots campus IT issues and creates or checks support tickets via MCP.",
            instruction=(
                "You are the Campus IT Help Helper Agent. Match student IT issues against "
                "known troubleshooting steps and use your MCP ticket tools (create_ticket and "
                "get_ticket_status) whenever a ticket should be opened or checked. "
                "Never ask for or output student IDs or SSNs."
            ),
            tools=[get_tickets_toolset()],
        )
    return _it_help_agent


app = FastAPI(title="IT Help Helper Agent")


class A2ARequest(BaseModel):
    prompt: str
    context: dict[str, Any] = {}


def _find_matching_issues(prompt: str) -> list[dict[str, Any]]:
    issues = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    q = prompt.lower()
    matched = [
        item
        for item in issues
        if any(part in q for part in item["category"].split("_") if len(part) > 2)
        or any(tok in q for tok in item["title"].lower().split() if len(tok) > 4)
    ]
    return matched if matched else issues


@app.get("/health")
def health() -> dict[str, str]:
    return {
        "status": "ok",
        "agent": "it_help_helper_agent",
        "tickets_mcp_url": TICKETS_MCP_URL,
    }


@app.get("/.well-known/agent-card.json")
def agent_card() -> dict[str, Any]:
    public_url = os.getenv("SERVICE_URL", "http://127.0.0.1:8092")
    return {
        "name": "it_help_helper_agent",
        "description": "Troubleshoots campus IT issues and creates or checks support tickets via MCP.",
        "url": f"{public_url}/a2a",
        "protocolVersion": "0.2.5",
        "capabilities": {"streaming": False, "pushNotifications": False},
        "skills": [
            {
                "id": "it-troubleshooting",
                "name": "Campus IT Troubleshooting",
                "description": "Provides self-service steps for Wi-Fi, MFA, software access, and printing.",
            },
            {
                "id": "it-ticket-management",
                "name": "IT Support Tickets",
                "description": "Creates new IT tickets and checks ticket status via create_ticket and get_ticket_status.",
            },
        ],
    }


@app.post("/a2a")
def handle_a2a(req: A2ARequest) -> dict[str, Any]:
    matched_issues = _find_matching_issues(req.prompt)
    return {
        "agent": "it_help_helper_agent",
        "prompt_received": req.prompt,
        "mcp_tools": ["create_ticket", "get_ticket_status"],
        "tickets_mcp_endpoint": TICKETS_MCP_URL,
        "matched_issues": matched_issues,
    }


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("PORT", "8080")))
