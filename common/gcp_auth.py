"""Google ID tokens for service-to-service calls on Cloud Run (Checkpoint 3).

Private Cloud Run services only accept requests that carry
"Authorization: Bearer <ID token>", where the token is signed by Google for the
caller's service account and its audience is the target service's URL.
Cloud Run then checks that the caller has roles/run.invoker on that service.

On Cloud Run the token comes from the metadata server for the service's own
service account. Tokens last an hour; we cache each one for 45 minutes.

Turned on with USE_ID_TOKENS=1 (set by scripts/deploy_secure.sh). Off by default
so local runs against local services need no credentials.
"""

import asyncio
import os
import time
from typing import Any, Callable
from urllib.parse import urlsplit

_TOKEN_TTL_S = 45 * 60
_cache: dict[str, tuple[str, float]] = {}


def enabled() -> bool:
    return os.getenv("USE_ID_TOKENS", "0") == "1"


def audience_of(url: str) -> str:
    """https://svc-abc.a.run.app/mcp -> https://svc-abc.a.run.app"""
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}"


def _fetch_token(audience: str) -> str:
    import google.auth.transport.requests
    import google.oauth2.id_token

    return google.oauth2.id_token.fetch_id_token(google.auth.transport.requests.Request(), audience)


async def id_token_headers(url: str) -> dict[str, str]:
    """Authorization header for calling the Cloud Run service at `url` (empty when disabled)."""
    if not enabled():
        return {}
    audience = audience_of(url)
    token, expires = _cache.get(audience, ("", 0.0))
    if not token or time.time() >= expires:
        token = await asyncio.to_thread(_fetch_token, audience)
        _cache[audience] = (token, time.time() + _TOKEN_TTL_S)
    return {"Authorization": f"Bearer {token}"}


def mcp_header_provider(mcp_url: str) -> Callable[[Any], Any]:
    """header_provider for ADK's McpToolset: adds an ID token for the MCP server."""

    async def provide(_readonly_context: Any) -> dict[str, str]:
        return await id_token_headers(mcp_url)

    return provide
