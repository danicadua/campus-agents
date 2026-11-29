import os

from google.adk.agents import LlmAgent
from google.adk.tools.mcp_tool import McpToolset
from google.adk.tools.mcp_tool.mcp_session_manager import StreamableHTTPConnectionParams

CALENDAR_MCP_URL = os.getenv(
    "CALENDAR_MCP_URL",
    "https://calendar-mcp-197253539689.us-central1.run.app/mcp",
)
MODEL = os.getenv("ADK_MODEL", "gemini-3.1-flash-lite")

root_agent = LlmAgent(
    name="advising_agent",
    model=MODEL,
    description="Checks and books academic advising appointment slots.",
    instruction=(
        "You are the campus Advising helper. Use list_slots to find open advising "
        "slots and book_slot to book one. When booking, use the student's first "
        "name only. Confirm the slot id, day, time and advisor after booking. "
        "Never ask for or repeat student IDs, SSNs, grades, money or health details."
    ),
    tools=[McpToolset(connection_params=StreamableHTTPConnectionParams(url=CALENDAR_MCP_URL))],
)
