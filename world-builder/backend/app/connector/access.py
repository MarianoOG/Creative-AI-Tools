"""Who can reach the backend when it is on the internet, and the links that open its files.

With ``MCP_API_KEY`` set, every request needs that key (``x-api-key``, or ``Authorization: Bearer``): the MCP
endpoint and the whole HTTP API, since both can spend API credits. Two paths do not: ``/health``, and
``/media/...``, whose links carry their own signature because an ``<img>`` or ``<video>`` cannot send a header.
A link opens one file, for a day. Without the key everything is open, which is only right on localhost: on
Cloud Run the backend refuses to start.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import time
from typing import Optional
from urllib.parse import quote

from starlette.datastructures import Headers
from starlette.responses import JSONResponse

import app.settings  # noqa: F401 (loads backend/.env)

API_KEY = os.environ.get("MCP_API_KEY", "").strip()
#: Where the backend is reached from outside (``https://...run.app``). Without it no links are made.
PUBLIC_URL = os.environ.get("PUBLIC_URL", "").strip().rstrip("/")
LINK_SECONDS = 24 * 3600
#: Links are signed with the key, so a short one could be guessed from any of them.
MIN_KEY_LENGTH = 32

if os.environ.get("K_SERVICE") and not API_KEY:  # K_SERVICE is set by Cloud Run
    raise RuntimeError("Set MCP_API_KEY: without it anyone with the URL could spend your API credits.")
if API_KEY and len(API_KEY) < MIN_KEY_LENGTH:
    raise RuntimeError(f"MCP_API_KEY needs at least {MIN_KEY_LENGTH} characters: openssl rand -hex 32")


class RequireKey:
    """ASGI middleware: 401 for a request without the key, when there is one."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if API_KEY and scope["type"] == "http" and not self._open(scope["path"]):
            headers = Headers(scope=scope)
            bearer = headers.get("authorization", "").removeprefix("Bearer ")
            if not any(hmac.compare_digest(sent.encode(), API_KEY.encode())
                       for sent in (headers.get("x-api-key", ""), bearer)):
                await JSONResponse({"detail": "Missing or wrong API key."}, 401)(scope, receive, send)
                return
        await self.app(scope, receive, send)

    @staticmethod
    def _open(path: str) -> bool:
        return path == "/health" or path.startswith("/media/")


def _signature(path: str, expires: int) -> str:
    return hmac.new(API_KEY.encode(), f"{path}\n{expires}".encode(), hashlib.sha256).hexdigest()


def link(path: str) -> Optional[str]:
    """A signed link to a data-relative ``path``, or ``None`` when the backend has no public address."""
    if not (API_KEY and PUBLIC_URL):
        return None
    # Rounded to the hour, so a view that refreshes keeps the same links and the browser its cache.
    expires = int(time.time()) // 3600 * 3600 + LINK_SECONDS
    return f"{PUBLIC_URL}/media/{quote(path)}?expires={expires}&signature={_signature(path, expires)}"


def link_is_valid(path: str, expires: int, signature: str) -> bool:
    return bool(API_KEY) and time.time() < expires and hmac.compare_digest(
        signature.encode(), _signature(path, expires).encode())
