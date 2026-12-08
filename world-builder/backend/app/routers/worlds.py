"""Worlds: create, rename and delete the settings assets are grouped into, and edit their style and context."""

from __future__ import annotations

from typing import Dict

from fastapi import APIRouter
from pydantic import BaseModel

from app.assets import costs
from app.assets.library import list_assets
from app.assets.story import list_pieces
from app.assets.worlds import (
    create_world, delete_world, list_worlds, read_context, read_style, rename_world, write_context, write_style,
)
from app.routers.common import active_renders, call, check_world

router = APIRouter(prefix="/worlds", tags=["worlds"])


class WorldName(BaseModel):
    name: str
    style: str = ""


class Style(BaseModel):
    style: str


class Context(BaseModel):
    context: str


@router.get("")
def get_worlds() -> Dict:
    """Every world with its asset and piece counts."""
    return {
        "worlds": [
            {"name": w, "asset_count": len(list_assets(w)), "piece_count": len(list_pieces(w))}
            for w in list_worlds()
        ]
    }


@router.post("", status_code=201)
def post_world(body: WorldName) -> Dict:
    return {"name": call(create_world, body.name, body.style)}


@router.patch("/{world}")
def patch_world(world: str, body: WorldName) -> Dict:
    return {"name": call(rename_world, world, body.name)}


@router.delete("/{world}", status_code=204)
def remove_world(world: str) -> None:
    call(delete_world, world)


@router.get("/{world}/style")
def get_style(world: str) -> Dict:
    """The world's style (in ``world.json``): every image generated in it uses this style."""
    return {"style": call(read_style, world)}


@router.put("/{world}/style")
def put_style(world: str, body: Style) -> Dict:
    check_world(world)
    call(write_style, world, body.style)
    return {"style": read_style(world)}


@router.get("/{world}/context")
def get_context(world: str) -> Dict:
    """The world's context (in ``world.json``): free notes on its premise, cast and tone, for reference only."""
    return {"context": call(read_context, world)}


@router.put("/{world}/context")
def put_context(world: str, body: Context) -> Dict:
    check_world(world)
    call(write_context, world, body.context)
    return {"context": read_context(world)}


@router.get("/{world}/costs")
def get_costs(world: str) -> Dict:
    """What every render in this world has billed so far: the running total and each entry, newest first."""
    check_world(world)
    entries = list(reversed(costs.read_log(world)))
    return {"total": round(sum(e["usd"] for e in entries), 2), "entries": entries}


@router.get("/{world}/renders")
def get_renders(world: str) -> Dict:
    """What is rendering in the world right now (frames, clips, checks and asset variations), oldest first: each
    with ``what``, ``kind``, ``piece`` and ``unit`` (its clip, scene, shot or asset) and ``seconds`` since it
    started. Nothing is queued: every render runs as soon as it is asked for."""
    check_world(world)
    return {"renders": active_renders(world)}
