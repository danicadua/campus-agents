"""Minimal A2A (Agent2Agent) protocol layer: JSON-RPC 2.0 over HTTPS.

Written by hand against the A2A spec (protocol version 0.3.0) so every
message on the wire is easy to read and explain in the code review.

Server side  (helpers):  mount_a2a(app, card, handler)
    GET  /.well-known/agent-card.json   -> Agent Card (how helpers are discovered)
    POST /a2a                           -> JSON-RPC methods:
         message/send    one request, one Task back
         message/stream  same request, Server-Sent Events: status updates
                         (submitted -> working -> completed/failed), then the final Task
         tasks/get       look up a Task by id

Client side (Coordinator):  fetch_agent_card(), stream_message()

JSON-RPC matches every reply to its request with the "id" field; the client
checks that id on every response it reads.
"""

import asyncio
import json
import logging
import os
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, AsyncIterator, Awaitable, Callable

import httpx

logger = logging.getLogger("a2a")

PROTOCOL_VERSION = "0.3.0"
A2A_PATH = "/a2a"
CARD_PATH = "/.well-known/agent-card.json"
_RETRYABLE_STATUS = {502, 503, 504}
_MAX_ATTEMPTS = 2

# JSON-RPC 2.0 error codes (standard) + A2A-specific codes.
PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603
TASK_NOT_FOUND = -32001

TERMINAL_STATES = {"completed", "failed", "canceled", "rejected"}


# --------------------------------------------------------------------------
# Small helpers for building protocol objects
# --------------------------------------------------------------------------

def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def new_id() -> str:
    return uuid.uuid4().hex


def text_part(text: str) -> dict[str, Any]:
    return {"kind": "text", "text": text}


def data_part(data: dict[str, Any]) -> dict[str, Any]:
    return {"kind": "data", "data": data}


def make_message(role: str, parts: list[dict[str, Any]], context_id: str | None = None,
                 task_id: str | None = None) -> dict[str, Any]:
    msg: dict[str, Any] = {"kind": "message", "messageId": new_id(), "role": role, "parts": parts}
    if context_id:
        msg["contextId"] = context_id
    if task_id:
        msg["taskId"] = task_id
    return msg


def message_text(message: dict[str, Any]) -> str:
    return "\n".join(p.get("text", "") for p in message.get("parts", []) if p.get("kind") == "text").strip()


def rpc_result(req_id: Any, result: Any) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def rpc_error(req_id: Any, code: int, message: str, data: Any = None) -> dict[str, Any]:
    err: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        err["data"] = data
    return {"jsonrpc": "2.0", "id": req_id, "error": err}


def build_agent_card(*, name: str, description: str, url: str, skills: list[dict[str, Any]],
                     streaming: bool = True, version: str = "1.0.0") -> dict[str, Any]:
    """Agent Card per A2A 0.3.0. `url` is the JSON-RPC endpoint (…/a2a)."""
    return {
        "protocolVersion": PROTOCOL_VERSION,
        "name": name,
        "description": description,
        "url": url,
        "preferredTransport": "JSONRPC",
        "version": version,
        "capabilities": {"streaming": streaming, "pushNotifications": False, "stateTransitionHistory": True},
        "defaultInputModes": ["text/plain"],
        "defaultOutputModes": ["text/plain", "application/json"],
        "skills": skills,
    }


# --------------------------------------------------------------------------
# What a helper's handler yields
# --------------------------------------------------------------------------

@dataclass
class Status:
    """A progress update, sent to the caller as state=working."""
    text: str


@dataclass
class Result:
    """The final answer: human-readable text plus optional structured data."""
    text: str
    data: dict[str, Any] = field(default_factory=dict)


Handler = Callable[[str, dict[str, Any]], AsyncIterator[Any]]  # yields Status / Result


# --------------------------------------------------------------------------
# Server side
# --------------------------------------------------------------------------

class TaskStore:
    """In-memory task store (fine for a demo; Cloud Run instances are short-lived)."""

    def __init__(self, max_tasks: int = 500):
        self._tasks: dict[str, dict[str, Any]] = {}
        self._max = max_tasks

    def create(self, message: dict[str, Any]) -> dict[str, Any]:
        task_id = new_id()
        context_id = message.get("contextId") or new_id()
        message = {**message, "taskId": task_id, "contextId": context_id}
        task = {
            "kind": "task",
            "id": task_id,
            "contextId": context_id,
            "status": {"state": "submitted", "timestamp": now_iso()},
            "history": [message],
            "artifacts": [],
        }
        if len(self._tasks) >= self._max:
            self._tasks.pop(next(iter(self._tasks)))
        self._tasks[task_id] = task
        return task

    def get(self, task_id: str) -> dict[str, Any] | None:
        return self._tasks.get(task_id)


def set_status(task: dict[str, Any], state: str, text: str | None = None) -> dict[str, Any]:
    status: dict[str, Any] = {"state": state, "timestamp": now_iso()}
    if text:
        status["message"] = make_message("agent", [text_part(text)], task["contextId"], task["id"])
    task["status"] = status
    return status


def status_event(task: dict[str, Any], final: bool) -> dict[str, Any]:
    return {
        "kind": "status-update",
        "taskId": task["id"],
        "contextId": task["contextId"],
        "status": task["status"],
        "final": final,
    }


def validate_rpc(body: Any) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """Return (request, None) if valid, else (None, error_response)."""
    if not isinstance(body, dict) or body.get("jsonrpc") != "2.0" or not isinstance(body.get("method"), str):
        req_id = body.get("id") if isinstance(body, dict) else None
        return None, rpc_error(req_id, INVALID_REQUEST, "Invalid JSON-RPC 2.0 request")
    return body, None


def validate_send_params(params: Any) -> tuple[dict[str, Any] | None, str | None]:
    if not isinstance(params, dict) or not isinstance(params.get("message"), dict):
        return None, "params.message is required"
    msg = params["message"]
    if msg.get("role") != "user" or not isinstance(msg.get("parts"), list) or not msg["parts"]:
        return None, "params.message needs role='user' and at least one part"
    if not message_text(msg):
        return None, "params.message needs a text part"
    return msg, None


async def run_task(handler: Handler, task: dict[str, Any], text: str) -> AsyncIterator[dict[str, Any]]:
    """Drive a handler and yield A2A events (status-update dicts), ending with the full Task."""
    set_status(task, "working", "Task received")
    yield status_event(task, final=False)
    final: Result | None = None
    try:
        async for item in handler(text, {"task_id": task["id"], "context_id": task["contextId"]}):
            if isinstance(item, Status):
                set_status(task, "working", item.text)
                yield status_event(task, final=False)
            elif isinstance(item, Result):
                final = item
    except Exception as exc:  # report failure inside the protocol, not as an HTTP 500
        logger.exception("task %s failed", task["id"])
        set_status(task, "failed", f"Helper error: {type(exc).__name__}: {exc}")
        yield task
        return

    if final is None:
        set_status(task, "failed", "Helper finished without an answer")
        yield task
        return

    parts = [text_part(final.text)]
    if final.data:
        parts.append(data_part(final.data))
    task["artifacts"].append({"artifactId": new_id(), "name": "answer", "parts": parts})
    task["history"].append(make_message("agent", [text_part(final.text)], task["contextId"], task["id"]))
    set_status(task, "completed")
    yield task


def _log_hop(direction: str, method: str, req_id: Any, task_id: str | None, size: int, agent: str) -> None:
    # One structured line per hop; Cloud Logging parses JSON lines (used for Dec 5 measurements).
    logger.info(json.dumps({
        "hop": direction, "agent": agent, "method": method, "rpc_id": req_id,
        "task_id": task_id, "bytes": size, "ts": time.time(),
    }))


def mount_a2a(app: Any, card_factory: Callable[[str], dict[str, Any]], handler: Handler) -> None:
    """Add the Agent Card and JSON-RPC endpoint to a FastAPI app.

    card_factory(base_url) returns the card; base_url is this service's public URL.
    """
    from fastapi import Request
    from fastapi.responses import JSONResponse, StreamingResponse

    # Helpers never configured logging, so INFO hop lines were dropped. Send them to stdout
    # (Cloud Run forwards stdout to Cloud Logging).
    logging.basicConfig(level=logging.INFO)
    store = TaskStore()

    def public_base_url(request: Request) -> str:
        configured = os.getenv("SERVICE_URL")
        if configured:
            return configured.rstrip("/")
        host = request.headers.get("x-forwarded-host") or request.headers.get("host", "localhost")
        proto = request.headers.get("x-forwarded-proto")
        if not proto:
            proto = "http" if host.startswith(("localhost", "127.0.0.1", "0.0.0.0")) else "https"
        return f"{proto}://{host}"

    @app.get(CARD_PATH)
    async def agent_card(request: Request) -> JSONResponse:
        return JSONResponse(card_factory(public_base_url(request)))

    @app.post(A2A_PATH)
    async def jsonrpc(request: Request):
        agent_name = card_factory("")["name"]
        raw = await request.body()
        try:
            body = json.loads(raw)
        except (json.JSONDecodeError, UnicodeDecodeError):
            return JSONResponse(rpc_error(None, PARSE_ERROR, "Parse error: body is not valid JSON"))

        req, err = validate_rpc(body)
        if err:
            return JSONResponse(err)
        req_id, method, params = req.get("id"), req["method"], req.get("params")
        _log_hop("in", method, req_id, None, len(raw), agent_name)

        if method == "tasks/get":
            task_id = params.get("id") if isinstance(params, dict) else None
            task = store.get(task_id) if task_id else None
            if not task:
                return JSONResponse(rpc_error(req_id, TASK_NOT_FOUND, "Task not found"))
            return JSONResponse(rpc_result(req_id, task))

        if method not in ("message/send", "message/stream"):
            return JSONResponse(rpc_error(req_id, METHOD_NOT_FOUND, f"Method not found: {method}"))

        message, problem = validate_send_params(params)
        if problem:
            return JSONResponse(rpc_error(req_id, INVALID_PARAMS, problem))

        task = store.create(message)
        text = message_text(message)

        if method == "message/send":
            final_task = None
            async for event in run_task(handler, task, text):
                final_task = event if event.get("kind") == "task" else final_task
            payload = rpc_result(req_id, final_task)
            _log_hop("out", method, req_id, task["id"], len(json.dumps(payload)), agent_name)
            return JSONResponse(payload)

        async def sse() -> AsyncIterator[str]:
            yield f"data: {json.dumps(rpc_result(req_id, dict(task, status=dict(task['status']))))}\n\n"
            async for event in run_task(handler, task, text):
                if event.get("kind") == "task":
                    # Final status-update (final=True) followed by the finished Task.
                    yield f"data: {json.dumps(rpc_result(req_id, status_event(task, final=True)))}\n\n"
                yield f"data: {json.dumps(rpc_result(req_id, event))}\n\n"
            _log_hop("out", method, req_id, task["id"], len(json.dumps(task)), agent_name)

        return StreamingResponse(sse(), media_type="text/event-stream")


# --------------------------------------------------------------------------
# Client side (used by the Coordinator)
# --------------------------------------------------------------------------

class A2AError(Exception):
    pass


async def auth_headers(url: str) -> dict[str, str]:
    """Google ID token for a private Cloud Run helper when USE_ID_TOKENS=1 (see common/gcp_auth.py)."""
    from common.gcp_auth import id_token_headers

    return await id_token_headers(url)


async def _sleep_backoff(attempt: int) -> None:
    await asyncio.sleep(0.5 * attempt)


async def fetch_agent_card(client: Any, base_url: str) -> dict[str, Any]:
    base = base_url.rstrip("/")
    last_exc: Exception | None = None
    for attempt in range(1, _MAX_ATTEMPTS + 1):
        try:
            resp = await client.get(
                base + CARD_PATH,
                headers=await auth_headers(base),
                timeout=60.0,
            )
            resp.raise_for_status()
            card = resp.json()
            for key in ("name", "url", "capabilities", "skills"):
                if key not in card:
                    raise A2AError(f"Agent Card at {base} is missing '{key}'")
            return card
        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
            last_exc = exc
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code not in _RETRYABLE_STATUS:
                raise
            last_exc = exc
        if attempt < _MAX_ATTEMPTS:
            logger.warning(
                "Retrying fetch_agent_card for %s (attempt %d/%d): %r",
                base,
                attempt + 1,
                _MAX_ATTEMPTS,
                last_exc,
            )
            await _sleep_backoff(attempt)
    if last_exc is None:
        raise A2AError(f"Unable to fetch Agent Card at {base}")
    raise last_exc


def _check_response(payload: dict[str, Any], req_id: str) -> dict[str, Any]:
    if payload.get("id") != req_id:
        raise A2AError(f"JSON-RPC id mismatch: sent {req_id}, got {payload.get('id')}")
    if "error" in payload:
        e = payload["error"]
        raise A2AError(f"A2A error {e.get('code')}: {e.get('message')}")
    return payload["result"]


async def stream_message(client: Any, card: dict[str, Any], text: str,
                         context_id: str | None = None, timeout: float = 90.0,
                         stats: dict[str, Any] | None = None) -> AsyncIterator[dict[str, Any]]:
    """Send text to a helper. Yields A2A results (status-update events, then the Task).

    Uses message/stream when the card says streaming is supported, else message/send.
    If `stats` is given, it is filled with the request size, response size and
    number of response messages, as sent on the wire (for the measurements).
    """
    stats = stats if stats is not None else {}
    endpoint = card["url"]
    audience = endpoint.rsplit(A2A_PATH, 1)[0]
    req_id = new_id()
    streaming = bool(card.get("capabilities", {}).get("streaming"))
    body = {
        "jsonrpc": "2.0",
        "id": req_id,
        "method": "message/stream" if streaming else "message/send",
        "params": {"message": make_message("user", [text_part(text)], context_id)},
    }
    headers = await auth_headers(audience)
    stats.update(rpc_id=req_id, method=body["method"], request_bytes=len(json.dumps(body)),
                 response_bytes=0, response_messages=0)

    if not streaming:
        for attempt in range(1, _MAX_ATTEMPTS + 1):
            try:
                resp = await client.post(endpoint, json=body, headers=headers, timeout=timeout)
                resp.raise_for_status()
                stats["response_bytes"] = len(resp.content)
                stats["response_messages"] = 1
                yield _check_response(resp.json(), req_id)
                return
            except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
                if attempt >= _MAX_ATTEMPTS:
                    raise
                logger.warning(
                    "Retrying A2A send to %s (attempt %d/%d): %r",
                    endpoint,
                    attempt + 1,
                    _MAX_ATTEMPTS,
                    exc,
                )
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code not in _RETRYABLE_STATUS or attempt >= _MAX_ATTEMPTS:
                    raise
                logger.warning(
                    "Retrying A2A send to %s (attempt %d/%d): %r",
                    endpoint,
                    attempt + 1,
                    _MAX_ATTEMPTS,
                    exc,
                )
            await _sleep_backoff(attempt)
        return

    headers["Accept"] = "text/event-stream"
    for attempt in range(1, _MAX_ATTEMPTS + 1):
        try:
            async with client.stream("POST", endpoint, json=body, headers=headers, timeout=timeout) as resp:
                resp.raise_for_status()
                async for line in resp.aiter_lines():
                    stats["response_bytes"] += len(line.encode()) + 1
                    if line.startswith("data:"):
                        stats["response_messages"] += 1
                        yield _check_response(json.loads(line[5:].strip()), req_id)
                return
        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
            if attempt >= _MAX_ATTEMPTS:
                raise
            logger.warning(
                "Retrying A2A stream to %s (attempt %d/%d): %r",
                endpoint,
                attempt + 1,
                _MAX_ATTEMPTS,
                exc,
            )
            await _sleep_backoff(attempt)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code not in _RETRYABLE_STATUS or attempt >= _MAX_ATTEMPTS:
                raise
            logger.warning(
                "Retrying A2A stream to %s after HTTP %d (attempt %d/%d)",
                endpoint,
                exc.response.status_code,
                attempt + 1,
                _MAX_ATTEMPTS,
            )
            await _sleep_backoff(attempt)


def task_answer(task: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """Pull (text, data) out of a finished Task's artifacts."""
    texts: list[str] = []
    data: dict[str, Any] = {}
    for artifact in task.get("artifacts", []):
        for part in artifact.get("parts", []):
            if part.get("kind") == "text":
                texts.append(part["text"])
            elif part.get("kind") == "data":
                data.update(part.get("data", {}))
    if not texts:
        status_msg = task.get("status", {}).get("message")
        if status_msg:
            texts.append(message_text(status_msg))
    return "\n".join(texts).strip(), data
