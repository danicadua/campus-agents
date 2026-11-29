import json
import os
import threading
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer

DATA_PATH = Path(
    os.getenv(
        "CAMPUS_DATA_PATH",
        Path(__file__).resolve().parents[2] / "data" / "campus_data.json",
    )
)

_LOCK = threading.Lock()


def _load_data() -> dict[str, Any]:
    with DATA_PATH.open("r", encoding="utf-8") as f:
        return json.load(f)


def _save_data(data: dict[str, Any]) -> None:
    tmp_path = DATA_PATH.with_suffix(".json.tmp")
    with tmp_path.open("w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    tmp_path.replace(DATA_PATH)


mcp = MCPServer("Campus Calendar MCP")


@mcp.tool()
def list_slots(
    date: str | None = None,
    mode: str | None = None,
    only_available: bool = True,
) -> dict[str, Any]:
    """List advising appointment slots, optionally filtered by date (YYYY-MM-DD), mode, or availability."""
    with _LOCK:
        payload = _load_data()
        slots = payload.get("advising_slots", [])
        filtered = []
        for slot in slots:
            if only_available and not slot.get("available", False):
                continue
            if date and slot.get("date") != date:
                continue
            if mode and slot.get("mode") != mode:
                continue
            filtered.append(slot)
        return {"count": len(filtered), "slots": filtered}


@mcp.tool()
def book_slot(slot_id: str, student_name: str = "Campus Student") -> dict[str, Any]:
    """Book an available advising slot by slot_id and mark it unavailable."""
    with _LOCK:
        payload = _load_data()
        slots = payload.get("advising_slots", [])
        for slot in slots:
            if slot.get("slot_id") == slot_id:
                if not slot.get("available", False):
                    return {
                        "booked": False,
                        "reason": f"Slot {slot_id} is no longer available.",
                        "slot": slot,
                    }
                slot["available"] = False
                slot["booked_by"] = student_name
                _save_data(payload)
                return {
                    "booked": True,
                    "booking_id": f"bkg-{slot_id}",
                    "slot": slot,
                }
        return {"booked": False, "reason": f"Slot {slot_id} not found."}


if __name__ == "__main__":
    mcp.run(
        transport="streamable-http",
        host=os.getenv("HOST", "127.0.0.1"),
        port=int(os.getenv("PORT", "8081")),
    )
