"""World Builder's backend: every action at ``POST /api/<name>``, files at ``/media`` and the MCP server at ``/mcp``.
Run it from ``backend/`` with ``uvicorn app.main:app --reload``.

With ``MCP_API_KEY`` set, every request needs that key (``x-api-key``, or ``Authorization: Bearer``), since both the
actions and the tools can spend API credits. Without it everything is open, which is only right on localhost.
"""

import hmac
import os

from fastapi import Body, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from pydantic import ValidationError, validate_call

from app import media
from app.actions import ACTIONS
from app.files import media_file
from app.tools import http_app, mcp

if os.environ.get("K_SERVICE") and not media.API_KEY:  # Cloud Run sets K_SERVICE
    raise RuntimeError("Set MCP_API_KEY: without it anyone with the URL could spend your API credits.")
if media.API_KEY and len(media.API_KEY) < 32:  # links are signed with it: a short one could be guessed from any of them
    raise RuntimeError("MCP_API_KEY needs at least 32 characters: openssl rand -hex 32")


def _has_key(headers) -> bool:
    sent = headers.get("x-api-key") or headers.get("authorization", "").removeprefix("Bearer ")
    return not media.API_KEY or hmac.compare_digest(sent.encode(), media.API_KEY.encode())


class RequireKey:
    """Middleware: 401 without the key. ``/media`` checks for itself, because a signed link opens it too."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        app = self.app
        if scope["type"] == "http" and scope["path"] != "/health" and not scope["path"].startswith("/media/") \
                and not _has_key(Request(scope).headers):
            app = JSONResponse({"detail": "Missing or wrong API key."}, 401)
        await app(scope, receive, send)


app = FastAPI(title="World Builder", lifespan=lambda _: mcp.session_manager.run())
app.add_middleware(RequireKey)
app.router.routes.extend(http_app.routes)  # /mcp
_calls = {name: validate_call(action) for name, action in ACTIONS.items()}


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.post("/api/{name}")
def call(name: str, arguments: dict = Body({})):
    """Run one of the actions in actions.py with its arguments as JSON."""
    if name not in _calls:
        raise HTTPException(404, f"no action called {name!r}")
    try:
        return _calls[name](**arguments)
    except ValidationError as error:
        wrong = [f"{'.'.join(map(str, item['loc']))}: {item['msg']}" for item in error.errors()]
        raise HTTPException(400, "; ".join(wrong)) from error
    except ValueError as error:
        raise HTTPException(400, str(error)) from error
    except RuntimeError as error:
        raise HTTPException(502, str(error)) from error


@app.get("/media/{path:path}")
def get_media(path: str, request: Request, expires: int = 0, signature: str = "", thumb: bool = False):
    """A file, whole or by range, or its ``thumb``: for a signed link, or for a request with the key."""
    if not (_has_key(request.headers) or media.link_is_valid(path, expires, signature)):
        raise HTTPException(403, "This link has expired. Refresh the page to get a new one.")
    cache = {"Cache-Control": "private, max-age=86400"}
    try:
        file = media_file(path)
        return Response(media.picture(file), media_type="image/jpeg", headers=cache) if thumb else FileResponse(
            file, headers=cache)
    except ValueError as error:
        raise HTTPException(404, str(error)) from error
