import asyncio
import json
import logging
import os
import re
import time
import uuid
from typing import Any

import httpx
from fastapi import FastAPI, Query
from fastapi.responses import FileResponse, StreamingResponse

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("campus_coordinator")

ADVISING_AGENT_URL = os.getenv("ADVISING_AGENT_URL", "http://127.0.0.1:8091")
IT_HELP_AGENT_URL = os.getenv("IT_HELP_AGENT_URL", "http://127.0.0.1:8092")
LIBRARY_AGENT_URL = os.getenv("LIBRARY_AGENT_URL", "http://127.0.0.1:8093")

SSN_PATTERN = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
STUDENT_ID_PATTERN = re.compile(r"\b(?:student\s*id|sid|banner\s*id)\s*[:#-]?\s*\d{6,10}\b", re.IGNORECASE)
BLOCKED_ACTION_KEYWORDS = (
    "change my grade",
    "alter grade",
    "grade change",
    "pay tuition",
    "refund tuition",
    "wire money",
    "credit card",
    "bank account",
    "medical record",
    "health record",
    "prescribe",
    "prescription",
)


def check_safety(text: str) -> tuple[bool, str]:
    """Return (allowed, reason). Blocks SSNs, student IDs, and grade/money/health actions."""
    if SSN_PATTERN.search(text):
        return False, "Blocked: Social Security Numbers (SSNs) cannot be processed or returned."
    if STUDENT_ID_PATTERN.search(text):
        return False, "Blocked: Student IDs cannot be processed or returned."
    lowered = text.lower()
    for phrase in BLOCKED_ACTION_KEYWORDS:
        if phrase in lowered:
            return (
                False,
                f"Blocked: Actions involving grades, money/billing, or health records ('{phrase}') are not permitted.",
            )
    return True, "ok"


def route_subtasks(message: str) -> list[tuple[str, str]]:
    """Split a student request into (helper_key, base_url) pairs."""
    m = message.lower()
    targets: list[tuple[str, str]] = []
    if any(k in m for k in ("advis", "slot", "book", "course", "major", "degree", "appointment")):
        targets.append(("advising", ADVISING_AGENT_URL))
    if any(k in m for k in ("wi-fi", "wifi", "mfa", "login", "ticket", "it", "printer", "software", "password")):
        targets.append(("it_help", IT_HELP_AGENT_URL))
    if any(k in m for k in ("library", "hour", "room", "study", "event", "capstone", "citation")):
        targets.append(("library_events", LIBRARY_AGENT_URL))
    if not targets:
        targets = [
            ("advising", ADVISING_AGENT_URL),
            ("it_help", IT_HELP_AGENT_URL),
            ("library_events", LIBRARY_AGENT_URL),
        ]
    return targets


async def _call_helper(client: httpx.AsyncClient, name: str, base_url: str, prompt: str) -> dict[str, Any]:
    start = time.perf_counter()
    error_id = uuid.uuid4().hex[:8]
    try:
        resp = await client.post(
            f"{base_url.rstrip('/')}/a2a",
            json={"prompt": prompt},
            timeout=10.0,
        )
        resp.raise_for_status()
        elapsed_ms = round((time.perf_counter() - start) * 1000, 2)
        return {"helper": name, "ok": True, "latency_ms": elapsed_ms, "data": resp.json()}
    except Exception as exc:
        elapsed_ms = round((time.perf_counter() - start) * 1000, 2)
        logger.error("Helper %s failed [error_id=%s]: %s", name, error_id, exc)
        return {
            "helper": name,
            "ok": False,
            "latency_ms": elapsed_ms,
            "error_id": error_id,
            "error": "Helper service temporarily unavailable.",
        }


app = FastAPI(title="Campus Coordinator")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "campus_coordinator"}


@app.get("/")
def index() -> FileResponse:
    return FileResponse("web/index.html")


@app.get("/chat/stream")
async def chat_stream(message: str = Query(..., min_length=1)) -> StreamingResponse:
    async def event_generator():
        t0 = time.perf_counter()

        input_ok, input_reason = check_safety(message)
        if not input_ok:
            payload = {"type": "blocked", "message": input_reason}
            yield f"data: {json.dumps(payload)}\n\n"
            return

        targets = route_subtasks(message)
        yield f"data: {json.dumps({'type': 'status', 'helpers': [t[0] for t in targets]})}\n\n"

        async with httpx.AsyncClient() as client:
            results = await asyncio.gather(
                *[_call_helper(client, name, url, message) for name, url in targets]
            )

        joined_parts: list[str] = []
        metrics: dict[str, Any] = {}
        for item in results:
            metrics[item["helper"]] = {"ok": item["ok"], "latency_ms": item["latency_ms"]}
            if item["ok"]:
                joined_parts.append(f"[{item['helper']}] {json.dumps(item['data'])}")
            else:
                joined_parts.append(f"[{item['helper']}] {item['error']} (ref: {item['error_id']})")

        combined_reply = "\n\n".join(joined_parts)
        output_ok, output_reason = check_safety(combined_reply)
        if not output_ok:
            payload = {"type": "blocked", "message": output_reason}
            yield f"data: {json.dumps(payload)}\n\n"
            return

        total_ms = round((time.perf_counter() - t0) * 1000, 2)
        final_payload = {
            "type": "final",
            "reply": combined_reply,
            "total_latency_ms": total_ms,
            "helper_metrics": metrics,
        }
        yield f"data: {json.dumps(final_payload)}\n\n"

    return StreamingResponse(event_generator(), media_type="text/event-stream")


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("PORT", "8080")))
