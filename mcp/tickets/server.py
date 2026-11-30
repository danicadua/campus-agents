import os
import uuid
from datetime import datetime, timezone
from typing import Any

from google.cloud import firestore
from mcp.server.mcpserver import MCPServer

COLLECTION_NAME = os.getenv("FIRESTORE_TICKETS_COLLECTION", "campus_tickets")
DATABASE_NAME = os.getenv("FIRESTORE_DATABASE", "(default)")
_FIRESTORE_CLIENT: firestore.Client | None = None


def get_firestore_client() -> firestore.Client:
    global _FIRESTORE_CLIENT
    if _FIRESTORE_CLIENT is not None:
        return _FIRESTORE_CLIENT

    project = os.getenv("GOOGLE_CLOUD_PROJECT") or os.getenv("GCP_PROJECT")
    kwargs: dict[str, Any] = {}
    if project:
        kwargs["project"] = project
    if DATABASE_NAME:
        kwargs["database"] = DATABASE_NAME

    _FIRESTORE_CLIENT = firestore.Client(**kwargs)
    return _FIRESTORE_CLIENT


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

    client = get_firestore_client()
    client.collection(COLLECTION_NAME).document(ticket_id).set(doc)
    return {"created": True, "storage": "firestore", "ticket": doc}


@mcp.tool()
def get_ticket_status(ticket_id: str) -> dict[str, Any]:
    """Fetch an existing support ticket by ticket_id from Firestore."""
    normalized_id = ticket_id.strip()
    client = get_firestore_client()
    snap = client.collection(COLLECTION_NAME).document(normalized_id).get()
    if not snap.exists:
        return {"found": False, "storage": "firestore", "ticket_id": normalized_id}
    return {"found": True, "storage": "firestore", "ticket": snap.to_dict()}


if __name__ == "__main__":
    mcp.run(
        transport="streamable-http",
        host=os.getenv("HOST", "0.0.0.0"),
        port=int(os.getenv("PORT", "8082")),
    )
