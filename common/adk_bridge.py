"""Run an ADK agent for one A2A task and turn its events into Status/Result updates."""

from __future__ import annotations

import json
import logging
import time
from typing import Any, AsyncIterator, Callable

from google.adk.agents import LlmAgent
from google.adk.runners import InMemoryRunner
from google.genai import types

from common.a2a import Result, Status

logger = logging.getLogger("adk_bridge")

# Retry Gemini calls that hit the rate limit (429) or a brief outage (503),
# with backoff, before the helper gives up.
GEMINI_RETRY_CONFIG = types.GenerateContentConfig(
    http_options=types.HttpOptions(
        retry_options=types.HttpRetryOptions(
            attempts=4, initial_delay=2.0, max_delay=20.0, http_status_codes=[429, 503]
        )
    )
)

TOOL_LABELS = {
    "list_slots": "Checking open advising slots (Calendar MCP: list_slots)",
    "book_slot": "Booking the advising slot (Calendar MCP: book_slot)",
    "create_ticket": "Opening an IT ticket (Tickets MCP: create_ticket)",
    "get_ticket_status": "Looking up the IT ticket (Tickets MCP: get_ticket_status)",
}


def tool_output(response: Any) -> Any:
    """Best-effort JSON from an MCP tool response as ADK hands it back."""
    if not isinstance(response, dict):
        return response
    if response.get("structuredContent"):
        sc = response["structuredContent"]
        return sc.get("result", sc) if isinstance(sc, dict) and set(sc) == {"result"} else sc
    content = response.get("content")
    if isinstance(content, list):
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text":
                try:
                    return json.loads(item["text"])
                except (json.JSONDecodeError, TypeError):
                    return item["text"]
    return response.get("result", response)


class AdkTaskRunner:
    """Holds one InMemoryRunner per helper; each A2A task gets a fresh session."""

    def __init__(self, agent: LlmAgent, app_name: str):
        self.agent = agent
        self.app_name = app_name
        self.runner = InMemoryRunner(agent=agent, app_name=app_name)

    async def run(
        self,
        text: str,
        ctx: dict[str, Any],
        collect: Callable[[str, Any, dict[str, Any]], None] | None = None,
    ) -> AsyncIterator[Status | Result]:
        """Yield a Status for every tool call, then one Result.

        collect(tool_name, tool_output, data) lets each helper copy key fields
        (booked slot, ticket id) into the structured part of its answer.
        """
        session = await self.runner.session_service.create_session(
            app_name=self.app_name, user_id="campus-demo", session_id=ctx["task_id"]
        )
        content = types.Content(role="user", parts=[types.Part(text=text)])
        data: dict[str, Any] = {"tool_calls": []}
        final_text = ""
        t0 = time.perf_counter()
        started: dict[str, tuple[float, int]] = {}  # call id -> (start time, request bytes)
        mcp_calls: list[dict[str, Any]] = []

        yield Status(f"{self.agent.name} is thinking")
        async for event in self.runner.run_async(
            user_id="campus-demo", session_id=session.id, new_message=content
        ):
            for call in event.get_function_calls():
                data["tool_calls"].append(call.name)
                started[call.id or call.name] = (time.perf_counter(), len(json.dumps(call.args or {}, default=str)))
                yield Status(TOOL_LABELS.get(call.name, f"Calling tool {call.name}"))
            for resp in event.get_function_responses():
                begin, req_bytes = started.pop(resp.id or resp.name, (None, 0))
                if begin is not None:
                    hop = {"tool": resp.name, "ms": round((time.perf_counter() - begin) * 1000, 1),
                           "request_bytes": req_bytes,
                           "response_bytes": len(json.dumps(resp.response, default=str))}
                    mcp_calls.append(hop)
                    logger.info(json.dumps({"hop": f"{self.app_name}->mcp", "task_id": ctx["task_id"],
                                            "ts": time.time(), **hop}))
                if collect:
                    collect(resp.name, tool_output(resp.response), data)
            if event.is_final_response() and event.content and event.content.parts:
                chunk = "".join(p.text or "" for p in event.content.parts if getattr(p, "text", None))
                if chunk:
                    final_text = chunk

        total_ms = round((time.perf_counter() - t0) * 1000, 1)
        mcp_ms = round(sum(c["ms"] for c in mcp_calls), 1)
        # Helper's own view of its time: MCP tool calls vs. everything else (mostly Gemini).
        data["timings"] = {"helper_ms": total_ms, "mcp_ms": mcp_ms,
                           "llm_and_other_ms": round(total_ms - mcp_ms, 1), "mcp_calls": mcp_calls}
        logger.info(json.dumps({"hop": f"{self.app_name}:total", "task_id": ctx["task_id"],
                                "ts": time.time(), **{k: v for k, v in data["timings"].items() if k != "mcp_calls"}}))
        if not final_text:
            # Gemini gave no answer (e.g. an MCP server was unreachable, so its tools never loaded).
            # Say so plainly instead of a misleading "Done."
            final_text = (f"{self.agent.name} could not finish this request: a tool it needs "
                          "is unavailable right now. Nothing was created; please try again later.")
        yield Result(final_text, data)
