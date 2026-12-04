"""Campus Coordinator: chat app backend + A2A client.

1. Safety check on the student's message.
2. Discover helpers by reading their Agent Cards (/.well-known/agent-card.json).
3. Route the request using the skill tags in those cards (can pick several helpers).
4. Send each sub-task over A2A (JSON-RPC message/stream) at the same time and
   forward the helpers' streamed status updates (working -> completed) to the browser.
5. Join the answers, run the safety check again, send the final reply (SSE).

Run locally (from the repo root):  python coordinator/server.py   (port 8080)
"""

import asyncio
import json
import logging
import os
import re
import sys
import time
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # repo root, for `common`

import httpx
from fastapi import FastAPI, Query
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse

from common.a2a import TERMINAL_STATES, fetch_agent_card, message_text, stream_message, task_answer

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("campus_coordinator")

REPO_ROOT = Path(__file__).resolve().parents[1]
WEB_INDEX = Path(os.getenv("WEB_INDEX", REPO_ROOT / "web" / "index.html"))

HELPER_URLS = {
    "advising": os.getenv("ADVISING_AGENT_URL", "http://127.0.0.1:8091"),
    "it_help": os.getenv("IT_HELP_AGENT_URL", "http://127.0.0.1:8092"),
    "library_events": os.getenv("LIBRARY_AGENT_URL", "http://127.0.0.1:8093"),
}
HELPER_TIMEOUT_S = float(os.getenv("HELPER_TIMEOUT_S", "90"))

# ---------------------------------------------------------------------------
# Safety rule: nothing with SSNs, student IDs, or grade/money/health actions
# gets in or out.
# ---------------------------------------------------------------------------

SSN_PATTERN = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
STUDENT_ID_PATTERN = re.compile(r"\b(?:student\s*id|sid|banner\s*id|v\s*number)\s*[:#-]?\s*[vV]?\d{6,10}\b", re.IGNORECASE)
BLOCKED_ACTION_KEYWORDS = (
    "change my grade", "alter grade", "grade change", "pay tuition", "refund tuition",
    "wire money", "credit card", "bank account", "medical record", "health record",
    "prescribe", "prescription",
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
            return False, f"Blocked: Actions involving grades, money/billing, or health records ('{phrase}') are not permitted."
    return True, "ok"


# ---------------------------------------------------------------------------
# Discovery: read each helper's Agent Card
# ---------------------------------------------------------------------------

_cards: dict[str, dict[str, Any]] = {}
_cards_lock = asyncio.Lock()


async def discover(client: httpx.AsyncClient, refresh: bool = False) -> dict[str, dict[str, Any]]:
    async with _cards_lock:
        for key, base in HELPER_URLS.items():
            if key in _cards and not refresh:
                continue
            try:
                _cards[key] = await fetch_agent_card(client, base)
                logger.info("Discovered %s at %s (skills: %s)", _cards[key]["name"], _cards[key]["url"],
                            [s["id"] for s in _cards[key]["skills"]])
            except Exception as exc:
                logger.warning("Could not read Agent Card for %s at %s: %r", key, base, exc)
                _cards.pop(key, None)
        return dict(_cards)


# Extra words per helper, on top of the skill tags read from the cards.
EXTRA_KEYWORDS = {
    "advising": ("advisor", "advising", "meeting", "slot", "course", "major", "degree"),
    "it_help": ("wifi", "internet", "password", "email", "laptop", "canvas", "broken"),
    "library_events": ("library", "event", "events", "hours", "study"),
}


def _normalize(text: str) -> str:
    return " " + re.sub(r"[^a-z0-9]+", " ", text.lower().replace("wi-fi", "wifi")) + " "


def route_subtasks(message: str, cards: dict[str, dict[str, Any]]) -> list[str]:
    """Pick helpers whose card skill tags (or extra keywords) appear in the message."""
    text = _normalize(message)
    chosen = []
    for key, card in cards.items():
        words = set(EXTRA_KEYWORDS.get(key, ()))
        for skill in card.get("skills", []):
            words.update(t.lower() for t in skill.get("tags", []))
        if any(f" {_normalize(w).strip()} " in text for w in words):
            chosen.append(key)
    return chosen or list(cards)  # unclear request: ask every helper


# ---------------------------------------------------------------------------
# Calling helpers over A2A
# ---------------------------------------------------------------------------

async def call_helper(client: httpx.AsyncClient, key: str, card: dict[str, Any], text: str,
                      queue: asyncio.Queue) -> dict[str, Any]:
    start = time.perf_counter()
    sent_at = time.time()
    result: dict[str, Any] = {"helper": key, "agent": card["name"], "ok": False}
    wire: dict[str, Any] = {}
    try:
        async with asyncio.timeout(HELPER_TIMEOUT_S):
            async for event in stream_message(client, card, text, timeout=HELPER_TIMEOUT_S, stats=wire):
                if event.get("kind") == "status-update":
                    status = event["status"]
                    note = message_text(status["message"]) if status.get("message") else ""
                    await queue.put({"type": "helper_status", "helper": key, "state": status["state"],
                                     "text": note, "task_id": event["taskId"]})
                elif event.get("kind") == "task":
                    result["task_id"] = event["id"]
                    result["state"] = event["status"]["state"]
                    if event["status"]["state"] in TERMINAL_STATES:
                        reply, data = task_answer(event)
                        result.update(ok=event["status"]["state"] == "completed", reply=reply, data=data)
        if "reply" not in result:
            result["reply"] = "The helper ended without a final answer."
    except TimeoutError:
        result.update(state="timeout", reply=f"{card['name']} did not answer within {HELPER_TIMEOUT_S:.0f}s.")
    except Exception as exc:
        logger.error("Helper %s failed: %s", key, exc)
        result.update(state="error", reply=f"{card['name']} is unavailable right now.")
    result["latency_ms"] = round((time.perf_counter() - start) * 1000, 1)
    result["a2a"] = {k: wire.get(k) for k in ("method", "request_bytes", "response_bytes", "response_messages")}
    # One structured line per hop; Cloud Logging parses JSON lines (Dec 5 measurements).
    logger.info(json.dumps({
        "hop": "coordinator->" + key, "ts": sent_at, "rpc_id": wire.get("rpc_id"),
        "task_id": result.get("task_id"), "state": result.get("state"),
        "latency_ms": result["latency_ms"], **result["a2a"],
    }))
    return result


app = FastAPI(title="Campus Coordinator")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "campus_coordinator"}


@app.get("/")
def index() -> FileResponse:
    return FileResponse(WEB_INDEX)


@app.get("/agents")
async def agents() -> JSONResponse:
    """Show which helpers were discovered and what their cards say."""
    async with httpx.AsyncClient() as client:
        cards = await discover(client, refresh=True)
    return JSONResponse({key: {"name": c["name"], "url": c["url"], "skills": [s["id"] for s in c["skills"]],
                               "streaming": c["capabilities"].get("streaming")} for key, c in cards.items()})


def sse(payload: dict[str, Any]) -> str:
    return f"data: {json.dumps(payload)}\n\n"


@app.get("/chat/stream")
async def chat_stream(message: str = Query(..., min_length=1, max_length=2000)) -> StreamingResponse:
    async def event_generator():
        t0 = time.perf_counter()

        ok, reason = check_safety(message)
        if not ok:
            yield sse({"type": "blocked", "message": reason})
            return

        async with httpx.AsyncClient() as client:
            cards = await discover(client)
            if len(cards) < len(HELPER_URLS):
                cards = await discover(client, refresh=True)
            if not cards:
                yield sse({"type": "final", "reply": "No helper agents are reachable right now.", "helpers": {}})
                return

            targets = route_subtasks(message, cards)
            yield sse({"type": "status", "helpers": [cards[k]["name"] for k in targets]})

            queue: asyncio.Queue = asyncio.Queue()
            jobs = [asyncio.create_task(call_helper(client, k, cards[k], message, queue)) for k in targets]
            pending = set(jobs)
            while pending:
                getter = asyncio.create_task(queue.get())
                done, _ = await asyncio.wait(pending | {getter}, return_when=asyncio.FIRST_COMPLETED)
                if getter in done:
                    yield sse(getter.result())
                else:
                    getter.cancel()
                pending -= done
            while not queue.empty():
                yield sse(queue.get_nowait())
            results = [j.result() for j in jobs]

        reply = "\n\n".join(r["reply"] for r in results if r.get("reply"))
        ok, reason = check_safety(reply)
        if not ok:
            yield sse({"type": "blocked", "message": reason})
            return

        yield sse({
            "type": "final",
            "reply": reply,
            "total_latency_ms": round((time.perf_counter() - t0) * 1000, 1),
            "helpers": {r["helper"]: {k: r.get(k) for k in ("agent", "ok", "state", "latency_ms", "task_id", "a2a", "data")}
                        for r in results},
        })

    return StreamingResponse(event_generator(), media_type="text/event-stream")


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("PORT", "8080")))
