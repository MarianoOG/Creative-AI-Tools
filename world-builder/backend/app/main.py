"""World Builder API, and its MCP server at ``/mcp``. Run from ``backend/`` with ``uvicorn app.main:app --reload``."""

from __future__ import annotations

from fastapi import FastAPI

from app.connector import access, media, sign_in
from app.connector.server import http_app, mcp
from app.routers import assets, story, worlds

TAGS = [
    {"name": "assets", "description": "Browse, generate, move and delete character, object and location images."},
    {"name": "worlds", "description": "The settings assets are grouped into, each with its own style."},
    {"name": "story", "description": "Pieces (video or still): their scripts, clips, scenes and shots, checks and renders."},
]

app = FastAPI(title="World Builder API", openapi_tags=TAGS, lifespan=lambda _: mcp.session_manager.run())
app.add_middleware(access.RequireKey)
app.include_router(assets.router)
app.include_router(worlds.router)
app.include_router(story.router)
app.include_router(media.router)
app.router.routes.extend([*http_app.routes, *sign_in.routes()])  # /mcp, and the way in to it


@app.get("/health", include_in_schema=False)
def health() -> dict:
    return {"status": "ok"}
