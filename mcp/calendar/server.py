import json
import os
from pathlib import Path

from mcp.server.mcpserver import MCPServer

mcp = MCPServer("calendar")

SLOTS = json.loads((Path(__file__).parent / "slots.json").read_text())


@mcp.tool()
def list_slots(day: str | None = None) -> list[dict]:
    """List open advising slots. Optionally filter by day, e.g. "Tuesday"."""
    open_slots = [s for s in SLOTS if not s["booked"]]
    if day:
        open_slots = [s for s in open_slots if s["day"].lower() == day.lower()]
    return open_slots


@mcp.tool()
def book_slot(slot_id: str, student_name: str) -> dict:
    """Book an advising slot by its id (e.g. "A3") for a fake student."""
    for s in SLOTS:
        if s["id"] == slot_id:
            if s["booked"]:
                return {"ok": False, "error": f"Slot {slot_id} is already booked"}
            s["booked"] = True
            s["student"] = student_name
            return {"ok": True, "slot": s}
    return {"ok": False, "error": f"No slot with id {slot_id}"}


if __name__ == "__main__":
    mcp.run(
        transport="streamable-http",
        host="0.0.0.0",
        port=int(os.environ.get("PORT", "8080")),
        stateless_http=True,
    )
