"""IT help helper agent: ADK LlmAgent + Tickets MCP tools, served over A2A.

Arsema's agent, moved onto the shared A2A layer (common/a2a.py) so the
Coordinator can call it with JSON-RPC. Her issue-matching logic is kept and
passed to the model as context.

Run locally (from the repo root):  python agents/it_help/agent.py   (port 8092)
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
from google.adk.tools.mcp_tool.mcp_session_manager import StreamableHTTPConnectionParams
from google.adk.tools.mcp_tool.mcp_toolset import McpToolset

from common.a2a import build_agent_card, mount_a2a
from common.gcp_auth import mcp_header_provider
from common.adk_bridge import GEMINI_RETRY_CONFIG, AdkTaskRunner


def _default_it_issues_path() -> Path:
    container_path = Path("/app/data/it_issues.json")
    if container_path.exists():
        return container_path
    return Path(__file__).resolve().parents[2] / "data" / "it_issues.json"


DATA_PATH = Path(os.getenv("IT_ISSUES_PATH") or _default_it_issues_path())
TICKETS_MCP_URL = os.getenv("TICKETS_MCP_URL", "http://127.0.0.1:8082/mcp")
MODEL_NAME = os.getenv("ADK_MODEL", "gemini-3.5-flash")

tickets_toolset = McpToolset(
    connection_params=StreamableHTTPConnectionParams(url=TICKETS_MCP_URL, timeout=15.0),
    # Checkpoint 3: the MCP server is private, so send an ID token for it.
    header_provider=mcp_header_provider(TICKETS_MCP_URL),
)

root_agent = LlmAgent(
    name="it_help_helper_agent",
    model=MODEL_NAME,
    generate_content_config=GEMINI_RETRY_CONFIG,
    description="Troubleshoots campus IT issues and creates or checks support tickets via MCP.",
    instruction=(
        "You are the Campus IT Help Helper Agent. You are called by another agent, so "
        "you get one message and must finish without asking follow-up questions.\n"
        "- Only handle the IT part of the message. Other agents handle advising, library "
        "and events, so say nothing about those.\n"
        "- The message may include KNOWN_ISSUES (matching entries from the campus IT "
        "knowledge base). Use their steps for a short self-service tip.\n"
        "- If the student reports something broken (Wi-Fi, MFA, login, printer, software) "
        "or asks you to fix it, call create_ticket with category 'it', a one-line summary "
        "and priority 'medium' (use 'high' only if they cannot work at all).\n"
        "- If they give a ticket id like tkt-1234abcd, call get_ticket_status.\n"
        "- If create_ticket is not available or returns an error, say the ticket system is "
        "unavailable right now and that no ticket was created. Never invent a ticket id.\n"
        "- Reply in 2-4 short sentences: the ticket id and status, then one or two tips.\n"
        "- Never ask for or output student IDs, SSNs, passwords, grades, money or health details."
    ),
    tools=[tickets_toolset],
)

runner = AdkTaskRunner(root_agent, app_name="it_help_helper")


def _find_matching_issues(prompt: str) -> list[dict[str, Any]]:
    issues = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    q = prompt.lower().replace("wi-fi", "wifi")
    return [
        item
        for item in issues
        if any(part in q for part in item["category"].split("_") if len(part) > 2)
        or any(tok in q for tok in item["title"].lower().replace("wi-fi", "wifi").split() if len(tok) > 4)
    ]


def collect(tool: str, output: Any, data: dict[str, Any]) -> None:
    if tool in ("create_ticket", "get_ticket_status") and isinstance(output, dict):
        ticket = output.get("ticket") or {}
        if ticket:
            data["ticket"] = {k: ticket.get(k) for k in ("ticket_id", "status", "priority", "summary")}


async def handle(text: str, ctx: dict[str, Any]):
    matches = _find_matching_issues(text)[:3]
    prompt = text if not matches else f"{text}\n\nKNOWN_ISSUES:\n{json.dumps(matches)}"
    async for update in runner.run(prompt, ctx, collect):
        yield update


def card(base_url: str) -> dict[str, Any]:
    return build_agent_card(
        name=root_agent.name,
        description=root_agent.description,
        url=f"{base_url}/a2a",
        streaming=True,
        skills=[
            {
                "id": "it-troubleshooting",
                "name": "Campus IT troubleshooting",
                "description": "Self-service steps for Wi-Fi, MFA, software access and printing.",
                "tags": ["it", "wifi", "mfa", "login", "printer", "software"],
                "examples": ["My Wi-Fi keeps dropping"],
            },
            {
                "id": "it-ticket-management",
                "name": "IT support tickets",
                "description": "Creates IT tickets and checks ticket status (create_ticket, get_ticket_status).",
                "tags": ["ticket", "it"],
                "examples": ["Fix my Wi-Fi", "What's the status of tkt-1a2b3c4d?"],
            },
        ],
    )


app = FastAPI(title="IT Help Helper Agent")
mount_a2a(app, card, handle)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "agent": root_agent.name, "tickets_mcp_url": TICKETS_MCP_URL}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("PORT", "8092")))
