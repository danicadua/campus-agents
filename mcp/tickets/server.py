import os
import uuid
from datetime import datetime, timezone
from typing import Any

from mcp.server.mcpserver import MCPServer

try:
    from google.cloud import firestore  # type: ignore
except Exception:  # pragma: no cover
    firestore = None  # type: ignore

COLLECTION_NAME = os.getenv("FIRESTORE_TICKETS_COLLECTION", "campus_tickets")
_MEMORY_TICKETS: dict[str, dict[str, Any]] = {}
_FIRESTORE_CLIENT = None


def _get_firestore_client():
    global _FIRESTORE_CLIENT
    if _FIRESTORE_CLIENT is not None:
        return _FIRESTORE_CLIENT
    if firestore is None:
        return None
    project = os.getenv("GOOGLE_CLOUD_PROJECT") or os.getenv("GCP_PROJECT")
    if not project:
        return None
    try:
        _FIRESTORE_CLIENT = firestore.Client(project=project)
        return _FIRESTORE_CLIENT
    except Exception:
        return None


mcp = MCPServer("Campus Tickets MCP")


@mcp.tool()
def create_ticket(
    category: str,
    summary: str,
    priority: str = "medium",
) -> dict[str, Any]:
    """Create a support ticket (IT, advising, or library) and persist it in Firestore."""
    ticket_id = f"tkt-{uuid.uuid4().hex[:8]}"
    now = datetime.now(timezone.utc).isoformat()
    doc = {
        "ticket_id": ticket_id,
        "category": category.strip().lower(),
        "summary": summary.strip(),
        "priority": priority.strip().lower(),
        "status": "open",
        "created_at": now,
        "updated_at": now,
    }

    client = _get_firestore_client()
    if client is not None:
        client.collection(COLLECTION_NAME).document(ticket_id).set(doc)
        storage = "firestore"
    else:
        _MEMORY_TICKETS[ticket_id] = doc
        storage = "memory_fallback"

    return {"created": True, "storage": storage, "ticket": doc}


@mcp.tool()
def get_ticket_status(ticket_id: str) -> dict[str, Any]:
    """Fetch an existing support ticket by ticket_id."""
    normalized_id = ticket_id.strip()
    client = _get_firestore_client()
    if client is not None:
        snap = client.collection(COLLECTION_NAME).document(normalized_id).get()
        if not snap.exists:
            return {"found": False, "ticket_id": normalized_id}
        return {"found": True, "storage": "firestore", "ticket": snap.to_dict()}

    ticket = _MEMORY_TICKETS.get(normalized_id)
    if not ticket:
        return {"found": False, "ticket_id": normalized_id}
    return {"found": True, "storage": "memory_fallback", "ticket": ticket}


if __name__ == "__main__":
    mcp.run(
        transport="streamable-http",
        host=os.getenv("HOST", "127.0.0.1"),
        port=int(os.getenv("PORT", "8082")),
    )
