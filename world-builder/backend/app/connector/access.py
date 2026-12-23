"""Who can reach the backend when it is on the internet, and the links that open its files.

With ``MCP_API_KEY`` set, every request needs that key (``x-api-key``, or ``Authorization: Bearer``): the MCP
endpoint and the whole HTTP API, since both can spend API credits. The MCP endpoint also takes the tokens that
:mod:`sign_in` gives. The paths that need neither are ``/health``, the sign-in itself, and ``/media/...``, whose
links carry their own signature because an ``<img>`` or ``<video>`` cannot send a header. A link opens one file, for
a day. Without the key everything is open, which is only right on localhost: on
Cloud Run the backend refuses to start.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
from typing import Dict, Optional
from urllib.parse import quote

from starlette.datastructures import Headers
from starlette.responses import JSONResponse

import app.settings  # noqa: F401 (loads backend/.env)

API_KEY = os.environ.get("MCP_API_KEY", "").strip()
#: Where the backend is reached from outside (``https://...run.app``). Without it no links are made.
PUBLIC_URL = os.environ.get("PUBLIC_URL", "").strip().rstrip("/")
LINK_SECONDS = 24 * 3600
#: Links and tokens are signed with the key, so a short one could be guessed from any of them.
MIN_KEY_LENGTH = 32

#: What a client with no access yet has to reach to get it.
SIGN_IN_PATHS = {"/authorize", "/token", "/register", "/sign-in", "/.well-known/oauth-authorization-server",
                 "/.well-known/oauth-protected-resource/mcp"}

if os.environ.get("K_SERVICE") and not API_KEY:  # K_SERVICE is set by Cloud Run
    raise RuntimeError("Set MCP_API_KEY: without it anyone with the URL could spend your API credits.")
if API_KEY and len(API_KEY) < MIN_KEY_LENGTH:
    raise RuntimeError(f"MCP_API_KEY needs at least {MIN_KEY_LENGTH} characters: openssl rand -hex 32")


def is_key(sent: str) -> bool:
    return bool(API_KEY) and hmac.compare_digest(sent.encode(), API_KEY.encode())


def sign(kind: str, text: str) -> str:
    return hmac.new(API_KEY.encode(), f"{kind}\n{text}".encode(), hashlib.sha256).hexdigest()


def seal(kind: str, data: Dict, seconds: Optional[int] = None) -> str:
    """``data`` as signed text (readable, not changeable), valid only as this ``kind`` and for ``seconds``."""
    if seconds is not None:
        data = {**data, "expires": time.time() + seconds}
    text = base64.urlsafe_b64encode(json.dumps(data, separators=(",", ":")).encode()).decode().rstrip("=")
    return f"{text}.{sign(kind, text)}"


def unseal(kind: str, sealed: str) -> Optional[Dict]:
    """What :func:`seal` was given, or ``None`` if it was changed, is another kind or has expired."""
    text, _, signature = sealed.rpartition(".")
    if not API_KEY or not hmac.compare_digest(signature.encode(), sign(kind, text).encode()):
        return None
    data = json.loads(base64.urlsafe_b64decode(text + "=" * (-len(text) % 4)))
    return data if data.get("expires", float("inf")) > time.time() else None


class RequireKey:
    """ASGI middleware: 401 for a request without the key (or a token, for MCP), when there is one."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if API_KEY and scope["type"] == "http" and not self._open(scope["path"]):
            headers = Headers(scope=scope)
            bearer = headers.get("authorization", "").removeprefix("Bearer ")
            mcp = scope["path"] == "/mcp"
            if not (is_key(headers.get("x-api-key", "")) or is_key(bearer) or (mcp and unseal("access", bearer))):
                # Where a client learns how to sign in.
                hint = {"WWW-Authenticate": f'Bearer resource_metadata="{PUBLIC_URL}/.well-known/'
                                            'oauth-protected-resource/mcp"'} if mcp and PUBLIC_URL else None
                await JSONResponse({"detail": "Missing or wrong API key."}, 401, hint)(scope, receive, send)
                return
        await self.app(scope, receive, send)

    @staticmethod
    def _open(path: str) -> bool:
        return path == "/health" or path in SIGN_IN_PATHS or path.startswith("/media/")


def _signature(path: str, expires: int) -> str:
    return sign("media", f"{path}\n{expires}")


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
