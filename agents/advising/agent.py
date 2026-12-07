"""Advising helper agent: ADK LlmAgent + Calendar MCP tools, served over A2A.

Run locally (from the repo root):  PYTHONPATH=. python agents/advising/agent.py   (port 8091)
"""

import asyncio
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

CALENDAR_MCP_URL = os.getenv(
    "CALENDAR_MCP_URL",
    "https://calendar-mcp-197253539689.us-central1.run.app/mcp",
)
MODEL_NAME = os.getenv("ADK_MODEL", "gemini-3.5-flash")
DEMO_STUDENT = os.getenv("DEMO_STUDENT_NAME", "Demo Student")  # fake student only

calendar_toolset = McpToolset(
    connection_params=StreamableHTTPConnectionParams(url=CALENDAR_MCP_URL, timeout=15.0),
    # Checkpoint 3: the MCP server is private, so send an ID token for it.
    header_provider=mcp_header_provider(CALENDAR_MCP_URL),
)

root_agent = LlmAgent(
    name="advising_helper_agent",
    model=MODEL_NAME,
    generate_content_config=GEMINI_RETRY_CONFIG,
    description="Helps students check, book and move academic advising appointments.",
    instruction=(
        "You are the Campus Advising Helper Agent. You are called by another agent, "
        "so you get one message and must finish the job without asking follow-up questions.\n"
        "- Only handle the advising part of the message. Other agents handle IT, library "
        "and events, so say nothing about those.\n"
        "- Always call list_slots first to see open slots.\n"
        "- If the student asks to book, move or reschedule an advising meeting, pick the "
        "open slot that best matches any day or time they mention (otherwise the earliest "
        "open slot) and call book_slot with that slot id and student_name "
        f"'{DEMO_STUDENT}'. Moving a meeting means booking the new slot.\n"
        "- If they only ask what is available, list the open slots and do not book.\n"
        "- Reply in 1-3 short sentences: the slot id, day, time and advisor.\n"
        "- Never ask for or output student IDs, SSNs, grades, money or health details."
    ),
    tools=[calendar_toolset],
)

runner = AdkTaskRunner(root_agent, app_name="advising_helper")


def collect(tool: str, output: Any, data: dict[str, Any]) -> None:
    if tool == "book_slot" and isinstance(output, dict):
        data["booking"] = output.get("slot") if output.get("ok") else {"error": output.get("error")}
    elif tool == "list_slots" and isinstance(output, list):
        data["open_slot_ids"] = [s.get("id") for s in output if isinstance(s, dict)]


async def handle(text: str, ctx: dict[str, Any]):
    delay = float(os.getenv("SIMULATE_DELAY_SEC", "0"))
    if delay > 0:
        await asyncio.sleep(delay)

    async for update in runner.run(text, ctx, collect):
        yield update


def card(base_url: str) -> dict[str, Any]:
    return build_agent_card(
        name=root_agent.name,
        description=root_agent.description,
        url=f"{base_url}/a2a",
        streaming=True,
        skills=[
            {
                "id": "advising-booking",
                "name": "Advising slots and booking",
                "description": "Lists open advising slots and books or moves an advising meeting.",
                "tags": ["advising", "appointment", "calendar", "reschedule"],
                "examples": ["Move my advising meeting to Tuesday", "What advising slots are open?"],
            }
        ],
    )


app = FastAPI(title="Advising Helper Agent")
mount_a2a(app, card, handle)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "agent": root_agent.name, "calendar_mcp": CALENDAR_MCP_URL}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("PORT", "8091")))
