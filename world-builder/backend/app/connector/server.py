"""World Builder as an MCP server: the tools a conversation needs, and an MCP app that shows the result.

The tools are not the HTTP API one to one. Each is a step of the work (set the world, write the script, check,
generate, look, correct), takes many items at once and calls the same functions the API does, in this process.

- ``view_world``, ``view_piece`` and ``generate`` carry the MCP app (``app.html``): the assistant gets text, the person
  gets the page, drawn from the ``structured_content``.
- Rendering runs in the background (:mod:`jobs`), and only within the ``budget_usd`` the person agreed to.
- ``look`` gives the assistant the images, and a contact sheet for a clip, so it can judge them.
"""

from __future__ import annotations

import base64
import functools
import json
import re
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path
from typing import Annotated, Any, Callable, Dict, List, Literal, Optional

from fastapi import HTTPException
from mcp.server import MCPServer
from mcp.server.apps import Apps, ResourceCsp
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import CallToolResult, ImageContent, TextContent, ToolAnnotations
from PIL import Image, UnidentifiedImageError
from pydantic import BaseModel, Field

from app.assets import costs, library, story
from app.assets.generation import ASPECT_RATIOS, ASSET_PRICE_ESTIMATES, MODELS, PRICE_ESTIMATES, PROVIDERS
from app.assets.prompt_manager import ASSET_DIRS, STYLES
from app.assets.worlds import list_worlds, slugify
from app.connector import access, jobs, media
from app.routers import assets as asset_routes, story as piece_routes, worlds as world_routes
from app.routers.common import call, check_world
from app.settings import relative, resolve

AssetType = Literal["character", "location", "object"]
ImageModel = Literal[tuple(PROVIDERS)]  # type: ignore[valid-type]
AspectRatio = Literal[tuple(ASPECT_RATIOS)]  # type: ignore[valid-type]

INSTRUCTIONS = """\
World Builder makes videos (or illustrated stills) in worlds with one visual style.

Work in this order, and stop after each step to show the result and ask the person before going on:
1. World: view_world, then save_world (style, context). Every render uses the style.
2. Assets: save_assets (characters, locations, objects), generate their images, look at them, correct the \
description, regenerate.
3. Script: write it with save_script, in Fountain. An episode is a "piece".
4. Check: check_piece says what the text leaves out, which assets are missing and what to build in the edit. Fix \
the script and check again until it is right: words are free, renders are not.
5. Key frames (optional for video, the result for stills): generate, look, correct.
6. Video: generate the clips, look at each one, change the text and regenerate only what is wrong.

Rules:
- Renders cost money. Before generate, say what will render and its price, and get a yes. budget_usd is what the \
person agreed to, never your own guess.
- generate returns at once; wait_for_renders says when it is done. A clip takes several minutes.
- After a render, look at it yourself and compare it with the script and the designs. Say honestly what is wrong.
- The person adds reference images with a button in the app (an image attached to the chat cannot reach a tool). \
Look at them (kind "reference") before describing the asset: they are inspiration, the description decides.
- Read next_steps in view_piece to know what comes next.
"""

#: Uploads per asset: what every image model takes.
MAX_UPLOADS = min(model["max_references"] for model in MODELS.values())

APP_URI = "ui://world-builder/app.html"

apps = Apps()


# --- shared ----------------------------------------------------------------------

def _tool(fn: Callable) -> Callable:
    """The library's and the API's refusals, as errors the assistant can read."""
    @functools.wraps(fn)
    def wrapped(*args: Any, **kwargs: Any) -> Any:
        try:
            return fn(*args, **kwargs)
        except HTTPException as exc:
            raise ToolError(str(exc.detail)) from exc
        except ValueError as exc:
            raise ToolError(str(exc)) from exc
    return wrapped


READ = ToolAnnotations(read_only_hint=True, open_world_hint=False)
WRITE = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False)
SPEND = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=True)
DESTROY = ToolAnnotations(read_only_hint=False, destructive_hint=True, open_world_hint=False)


def _text(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def _without_media(data: Any) -> Any:
    """``data`` without what only the app uses."""
    if isinstance(data, dict):
        return {key: _without_media(value) for key, value in data.items() if key != "media"}
    return [_without_media(value) for value in data] if isinstance(data, list) else data


def _shown(view: Dict, text: Any = None) -> CallToolResult:
    """A result the app draws from ``view``, and the assistant reads as ``text`` (the view itself when left out)."""
    return CallToolResult(content=[TextContent(type="text", text=_text(_without_media(view if text is None else text)))],
                          structured_content=view)


def _media(path: Optional[str]) -> Optional[Dict]:
    """How the app loads a file: signed links, or (with no public address) its path, for ``get_media``."""
    url = access.link(path) if path else None
    return {"path": path, "url": url, "thumb": f"{url}&thumb=true" if url else None} if path else None


def _file(path: Optional[str]) -> Optional[str]:
    """Where the person can open a file: a link, or its place on this computer."""
    return (access.link(path) or str(resolve(path))) if path else None


def _price(world: str, provider: str, frame: bool) -> float:
    """What one image costs: this world's average so far with the model, else a rough list price."""
    logged = [entry["usd"] for entry in costs.read_log(world)
              if entry["provider"] == provider and (entry["asset_type"] == "final") == frame
              and entry["asset_type"] != "video"]
    return round(sum(logged) / len(logged), 3) if logged else (
        PRICE_ESTIMATES if frame else ASSET_PRICE_ESTIMATES)[provider]


def _world_view(world: str) -> Dict:
    check_world(world)
    assets = []
    for asset in asset_routes.get_assets(world)["assets"]:
        preferred = library.variation_named(asset, asset["preferred"])
        assets.append({
            "type": asset["asset_type"], "name": asset["name"], "description": asset["description"],
            "preferred": asset["preferred"], "variations": [v["name"] for v in asset["variations"]],
            "references": [{"name": path.name, "media": _media(relative(path))}
                           for path in library.reference_files(world, library.reference_holder(asset))],
            "used_in": asset["used_in"]["pieces"], "media": _media(preferred["path"] if preferred else None),
        })
    style = world_routes.get_style(world)["style"]
    without_image = [asset["name"] for asset in assets if not asset["variations"]]
    pieces = piece_routes.get_pieces(world)["pieces"]
    steps = []
    if not style:
        steps.append("Write the world's style: nothing renders without it.")
    if not assets:
        steps.append("Create the characters, locations and objects.")
    if without_image:
        steps.append("Generate an image for " + ", ".join(without_image) + ".")
    if not pieces:
        steps.append("Write the first piece (an episode).")
    return {
        "view": "world", "world": world, "style": style, "context": world_routes.get_context(world)["context"],
        "assets": assets, "max_references": MAX_UPLOADS, "pieces": pieces, "spent_usd": round(costs.total(world), 2),
        "asset_price": _price(world, asset_routes.DEFAULT_PROVIDER, frame=False),
        "next_steps": steps, "rendering": jobs.rendering(world), "last_renders": jobs.results(world),
    }


def _check_view(check: Optional[Dict]) -> Optional[Dict]:
    """A current check, as it is read: ``None`` when there is none, or the text changed since."""
    if check is None:
        return None
    return {"text_leaves_out": check["missing"], **(check["assets"] or {}), "warnings": check["warnings"]}


def _state(path: Optional[str], stale: bool) -> str:
    return "none" if not path else "out of date" if stale else "current"


def _piece_view(world: str, piece: str) -> Dict:
    check_world(world)
    data = piece_routes.get_piece(world, piece)
    price = _price(world, data["final_provider"], frame=True)
    scenes = [{
        "id": scene["id"], "number": scene["number"], "heading": scene["heading"], "locations": scene["locations"],
        **({"check": _check_view(scene["check"])} if data["type"] == "still" else {}),
        "shots": [{
            "id": shot["id"], "number": f"{scene['number']}.{shot['number']}", "action": story._excerpt(shot["action"]),
            "characters": shot["characters"], "objects": shot["objects"],
            "frame": _state(shot["final_path"], shot["final_stale"]), "keyframe": shot["keyframe"],
            **({"text_leaves_out": shot["missing"]} if data["type"] == "still" else {}),
            "media": _media(shot["final_path"]),
        } for shot in scene["shots"]],
    } for scene in data["scenes"]]
    clips = [{
        "id": clip["id"], "number": clip["number"], "title": clip["title"], "seconds": clip["duration"],
        "price_usd": clip["price"], "shots": clip["shots"], "spoken_seconds": clip["spoken_seconds"],
        "references": [ref["label"] for ref in clip["references"]], "check": _check_view(clip["check"]),
        "video": _state(clip["video_path"], clip["video_stale"]), "file": _file(clip["video_path"]),
        "next_steps": clip["next_steps"], "media": _media(clip["video_path"]),
    } for clip in data["clips"]]
    return {
        "view": "piece", "world": world, "piece": piece, "title": data["title"], "synopsis": data["synopsis"],
        "type": data["type"], "aspect_ratio": data["aspect_ratio"], "image_model": data["final_provider"],
        "frame_price": price, "script": data["text"], "scenes": scenes, "clips": clips,
        "problems": data["lint"] + data["problems"], "unknown_tags": data["unknown_tags"],
        "versions": [version["name"] for version in story.list_versions(world, piece)[:5]],
        "rendering": [r for r in jobs.rendering(world) if r.get("piece") == piece],
        "last_renders": [r for r in jobs.results(world) if r["piece"] == piece],
    }


# --- the world ---------------------------------------------------------------------

@apps.tool(resource_uri=APP_URI, title="View a world", annotations=READ)
@_tool
def view_world(world: Annotated[Optional[str], Field(description="Leave out to list the worlds, the style presets "
                                                     "and the image models.")] = None) -> CallToolResult:
    """Show a world: its style, context, assets with their images, pieces (episodes), what it has spent and what to
    do next. Without a name, lists every world."""
    if world:
        return _shown(_world_view(world))
    options = {"style_presets": STYLES, "image_models": PROVIDERS, "aspect_ratios": ASPECT_RATIOS}
    view = {"view": "worlds", "worlds": world_routes.get_worlds()["worlds"]}
    return _shown(view, {**view, **options})


def save_world(
    world: str,
    create: Annotated[bool, Field(description="Make a new world with this name.")] = False,
    style: Annotated[Optional[str], Field(description="The visual style of every render: line, colour, light, texture. "
                                          "Free text, or the name of a preset.")] = None,
    context: Annotated[Optional[str], Field(description="Notes on premise, cast and tone. Never sent to a render."
                                            )] = None,
    new_name: Optional[str] = None,
) -> str:
    """Create a world, or change its style, context or name. A new style shows only in new renders."""
    if create:
        world = world_routes.post_world(world_routes.WorldName(name=world))["name"]
    check_world(world)
    if style is not None:
        world_routes.put_style(world, world_routes.Style(style=STYLES.get(style, style)))
    if context is not None:
        world_routes.put_context(world, world_routes.Context(context=context))
    if new_name:
        if jobs.unfinished(world):
            raise ValueError("Something is rendering in this world. Rename it when that is done.")
        world = world_routes.patch_world(world, world_routes.WorldName(name=new_name))["name"]
    view = _world_view(world)
    return _text({key: view[key] for key in ("world", "style", "context", "next_steps")})


class AssetInput(BaseModel):
    type: AssetType
    name: str
    description: Optional[str] = Field(None, description="What it looks like, in concrete visual words (not the "
                                       "style, which comes from the world). Required for a new asset.")
    preferred: Optional[str] = Field(None, description="The variation scripts use when they name only the asset.")
    new_name: Optional[str] = None


def save_assets(world: str, assets: List[AssetInput]) -> str:
    """Create or change characters, locations and objects, many at once. Free: images come from `generate`. An asset
    that exists (same type and name) is changed; renaming one updates every script."""
    check_world(world)
    done, failed = [], []
    for item in assets:
        name = slugify(item.name)
        try:
            if library.get_asset(world, item.type, name) is None:
                if item.new_name or item.preferred:
                    raise ValueError(f"no {item.type} called {name!r}")
                asset_routes.create(asset_routes.NewAsset(world=world, asset_type=item.type, name=name,
                                                          description=item.description or ""))
                done.append(f"created {name}")
            else:
                asset_routes.edit(asset_routes.AssetEdit(
                    world=world, asset_type=item.type, name=name, new_name=item.new_name,
                    description=item.description, preferred=item.preferred))
                done.append(f"changed {name}")
        except (HTTPException, ValueError) as exc:
            failed.append(f"{item.name}: {getattr(exc, 'detail', exc)}")
    return _text({"done": done, "failed": failed, "next_steps": _world_view(world)["next_steps"]})


# --- the script --------------------------------------------------------------------

@apps.tool(resource_uri=APP_URI, title="View a piece", annotations=READ)
@_tool
def view_piece(world: str, piece: str) -> CallToolResult:
    """Show a piece (an episode): its script, scenes and shots with their tags and frames, its clips with their
    check, video and next steps, its problems, and what is rendering. The ids here are the ones other tools take."""
    return _shown(_piece_view(world, piece))


def save_script(
    world: str,
    piece: Annotated[Optional[str], Field(description="The piece to change. Leave out to create one.")] = None,
    text: Annotated[Optional[str], Field(description="The whole script, in Fountain.")] = None,
    title: Annotated[Optional[str], Field(description="For a new piece.")] = None,
    synopsis: Annotated[str, Field(description="For a new piece.")] = "",
    type: Annotated[Literal["video", "still"], Field(description="For a new piece: clips, or one picture per shot."
                                                     )] = "video",
    aspect_ratio: Annotated[AspectRatio, Field(description="For a new piece.")] = "landscape",
    restore_version: Annotated[Optional[str], Field(description="Instead of text: a version from view_piece."
                                                    )] = None,
    confirm_removals: Annotated[bool, Field(description="Save even if shots that have a frame are removed. Only after "
                                            "the person agreed.")] = False,
) -> str:
    """Write a piece's script: create it, replace its text, or go back to a version. Calls no model, costs nothing.

    Fountain, as this app reads it:
    - `# Title` starts a clip: one multi-shot video of 4 to 30 seconds (video pieces only).
    - `INT. KITCHEN - DAY` starts a scene: one place and time. `= ...` under it is a note, never shown.
    - Each action paragraph is ONE shot. Say who or what is seen, what happens, the framing (wide, close-up) and
      the camera (still, slow push in). Name characters and objects as the world does.
    - Dialogue goes under its shot: the name in capitals on one line, the words on the next. Videos have no voices:
      dialogue is for the edit.

    Shots and clips that stay keep their frames and videos; those whose words changed are flagged out of date."""
    check_world(world)
    created = piece is None
    if restore_version and piece:
        piece_routes.restore_version(world, piece, piece_routes.Version(version=restore_version))
        changes: Any = f"restored {restore_version}"
    else:
        if text is None or not text.strip():
            raise ValueError("Send the script's text.")
        if created:
            found = re.search(r"^Title:[ \t]*(\S.*)$", text, re.MULTILINE)
            title = title or (found.group(1).strip() if found else "")
            piece = piece_routes.post_piece(world, piece_routes.NewPiece(
                title=title, synopsis=synopsis, aspect_ratio=aspect_ratio, type=type))["name"]
            if not found:
                text = story._title_page(title, synopsis) + text.lstrip()
        body = piece_routes.ScriptText(text=text)
        before = piece_routes.get_piece(world, piece)
        changes = piece_routes.preview(world, piece, body)["summary"]
        if changes["unlinked"]["frames"] and not confirm_removals:
            return _text({"saved": False, "changes": changes, "why": "This removes shots that have a frame. Tell the "
                          "person, and send it again with confirm_removals if they agree."})
        after = piece_routes.put_text(world, piece, body)["piece"]
        kept = {clip["id"] for clip in after["clips"]}
        lost = [clip["title"] for clip in before["clips"] if clip["video_path"] and clip["id"] not in kept]
        if created:
            changes = "created"
        elif lost:
            changes = {**changes, "clips_with_video_removed": lost, "undo": "restore_version, from view_piece"}
    view = _piece_view(world, piece)
    return _text({
        "saved": True, "piece": piece, "changes": changes, "problems": view["problems"],
        "unknown_tags": view["unknown_tags"], "shots": sum(len(scene["shots"]) for scene in view["scenes"]),
        "clips": [{key: clip[key] for key in ("id", "title", "seconds", "spoken_seconds", "price_usd", "next_steps")}
                  for clip in view["clips"]],
    })


class ClipEdit(BaseModel):
    id: str
    seconds: int = Field(description="4 to 30.")


class SceneEdit(BaseModel):
    id: str
    location: Optional[str] = Field(description="An asset (`market`) or one variation (`market:night`); null for none.")


class ShotEdit(BaseModel):
    id: str
    characters: Optional[List[str]] = Field(None, description="All of them: replaces the list. `mara` or `mara:older`.")
    objects: Optional[List[str]] = Field(None, description="All of them: replaces the list.")
    keyframe: Optional[bool] = Field(None, description="Whether its frame is sent as a reference with its clip.")


def edit_piece(
    world: str, piece: str, clips: List[ClipEdit] = [], scenes: List[SceneEdit] = [], shots: List[ShotEdit] = [],
    aspect_ratio: Optional[AspectRatio] = None, type: Optional[Literal["video", "still"]] = None,
    image_model: Annotated[Optional[ImageModel], Field(description="The model of its frames.")] = None,
) -> str:
    """Change what is not in the script: a clip's length, which assets are in a scene or shot (check_piece adds most of
    them on its own), which key frames are sent, and the piece's format. Use the ids from view_piece."""
    if aspect_ratio or type or image_model:
        piece_routes.patch_settings(world, piece, piece_routes.Settings(
            aspect_ratio=aspect_ratio, type=type, final_provider=image_model))
    for clip in clips:
        piece_routes.patch_clip(world, piece, clip.id, piece_routes.ClipEdit(duration=clip.seconds))
    for scene in scenes:
        piece_routes.patch_scene(world, piece, scene.id, piece_routes.SceneEdit(
            locations=[scene.location] if scene.location else []))
    for shot in shots:
        piece_routes.patch_shot(world, piece, shot.id, piece_routes.ShotEdit(
            characters=shot.characters, objects=shot.objects, keyframe=shot.keyframe))
    view = _piece_view(world, piece)
    return _text(_without_media({key: view[key] for key in ("type", "aspect_ratio", "image_model", "scenes",
                                                            "unknown_tags")} | {
        "clips": [{key: clip[key] for key in ("id", "seconds", "price_usd", "references", "next_steps")}
                  for clip in view["clips"]]}))


def check_piece(
    world: str, piece: str,
    ids: Annotated[List[str], Field(description="Clips (or a still piece's scenes) to check. Leave out for every one "
                                    "with no check of its current text.")] = [],
) -> str:
    """Check the script before paying for renders, a few seconds, nearly free: tags the assets in each shot, says what
    the text leaves out, which assets the world lacks, and what to build in the edit (voice-over, on-screen text,
    music...). A clip renders only after a check of its current text."""
    check_world(world)
    data = piece_routes.get_piece(world, piece)
    video = data["type"] == "video"
    units = data["clips"] if video else data["scenes"]
    has_shots = "shot_count" if video else "shots"
    chosen = ids or [unit["id"] for unit in units if unit["check"] is None and unit[has_shots]]
    route = piece_routes.check_clip if video else piece_routes.check_scene

    def run(unit: str) -> Optional[str]:
        try:
            route(world, piece, unit)
        except HTTPException as exc:
            return f"{unit}: {exc.detail}"
        return None

    with ThreadPoolExecutor(max_workers=4) as pool:
        failed = [failure for failure in pool.map(run, chosen) if failure]
    view = _piece_view(world, piece)
    if video:
        checked = [{key: clip[key] for key in ("id", "title", "check", "references", "next_steps")}
                   for clip in view["clips"]]
    else:
        checked = [{"id": scene["id"], "heading": scene["heading"], "check": scene["check"], "shots": [
            {key: shot[key] for key in ("id", "number", "characters", "objects", "text_leaves_out")}
            for shot in scene["shots"]]} for scene in view["scenes"]]
    return _text({"checked_now": len(chosen) - len(failed), "failed": failed, "results": checked})


# --- renders ------------------------------------------------------------------------

class Target(BaseModel):
    kind: Literal["asset", "frame", "clip"]
    id: str = Field(description="The asset's name, or the id of the shot (frame) or clip from view_piece.")
    asset_type: Optional[AssetType] = Field(None, description="For an asset.")
    variation: Optional[str] = Field(None, description="For an asset: a new or existing variation (`older`, `night`). "
                                     "Leave out for its preferred image.")
    change: str = Field("", description="For a new variation: what is different from the preferred image.")


def _asset_target(world: str, target: Target) -> Dict:
    if target.asset_type is None:
        raise ValueError(f"Give the asset_type of {target.id!r}.")
    asset = library.get_asset(world, target.asset_type, slugify(target.id))
    if asset is None:
        raise ValueError(f"no {target.asset_type} called {target.id!r}")
    return asset


def _asset_step(world: str, target: Target, asset: Dict, model: str) -> tuple[str, Callable]:
    """The variation a target means, and the call that renders it: again if it exists, else as a new one."""
    first = "panorama" if target.asset_type == "location" else "original"
    variation = slugify(target.variation or "") or asset["preferred"] or first
    if library.variation_named(asset, variation):
        body = asset_routes.Regenerate(world=world, asset_type=target.asset_type, name=asset["name"],
                                       variation=variation, provider=model)
        return variation, functools.partial(asset_routes.regenerate, body)
    return variation, functools.partial(asset_routes.add_variation, world, target.asset_type, asset["name"], variation,
                                        target.change, model, [])


@apps.tool(resource_uri=APP_URI, title="Generate images and videos", annotations=SPEND)
@_tool
def generate(
    world: str,
    targets: Annotated[List[Target], Field(min_length=1)],
    budget_usd: Annotated[float, Field(description="The most the person agreed to spend on this call.")],
    piece: Annotated[Optional[str], Field(description="For frames and clips.")] = None,
    image_model: Annotated[Optional[ImageModel], Field(description="For assets and frames. Leave out for the "
                                                       "default, or the piece's own.")] = None,
) -> CallToolResult:
    """Render assets, frames or clips. SPENDS MONEY: nothing starts when the estimate is over budget_usd. Something that
    already has an image or video gets a new one (the old file is kept). Renders run in the background: this returns at
    once, and wait_for_renders says when they are done."""
    check_world(world)
    data = piece_routes.get_piece(world, piece) if piece else None
    model = image_model or asset_routes.DEFAULT_PROVIDER
    planned: Dict[Any, jobs.Job] = {}
    estimate = 0.0
    for target in targets:
        if target.kind == "asset":
            asset = _asset_target(world, target)
            variation, step = _asset_step(world, target, asset, model)
            # One job per asset: its variations are drawn from its first image, so they go one after another.
            key = ("asset", target.asset_type, asset["name"])
            job = planned.setdefault(key, jobs.Job(world, key, asset["name"], [], None, "variation", asset["name"]))
            job.label += f" ({variation})"
            job.steps.append(step)
            estimate += _price(world, model, frame=False)
            continue
        if data is None:
            raise ValueError("Give the piece of these frames and clips.")
        if target.kind == "frame":
            scene, shot = story.find_shot(data, target.id)
            provider = image_model or data["final_provider"]
            label, kind, price = f"Frame {scene['number']}.{shot['number']}", "frame", _price(world, provider, True)
            step = functools.partial(piece_routes.generate_shot, world, piece, target.id,
                                     piece_routes.FinalFrame(provider=provider))
        else:
            clip = story.find_clip(data, target.id)
            label, kind, price = f"Clip {clip['number']} ({clip['title']})", "video", clip["price"]
            step = functools.partial(piece_routes.generate_clip, world, piece, target.id)
        key = (kind, piece, target.id)
        if key not in planned:
            planned[key] = jobs.Job(world, key, label, [step], piece, kind, target.id)
            estimate += price
    if estimate > budget_usd + 0.005:
        raise ValueError(f"This would cost about ${estimate:.2f}, over the budget of ${budget_usd:.2f}. Nothing was "
                         "started. Tell the person the price and ask.")
    jobs.start(list(planned.values()))
    failed = [f"{job.label}: {job.error}" for job in planned.values() if job.error]
    if len(failed) == len(planned):
        raise ValueError("; ".join(failed))
    return _shown(_piece_view(world, piece) if piece else _world_view(world), {
        "started": [job.label for job in planned.values() if not job.error], "failed": failed,
        "estimate_usd": round(estimate, 2), "next": "wait_for_renders, then look at each result."})


def wait_for_renders(
    world: str,
    seconds: Annotated[int, Field(ge=0, le=200, description="How long to wait at most. Some "
                                    "clients end a call after a minute.")] = 45,
) -> str:
    """Wait until everything rendering in the world is done, or the time is up, and say how each one ended. Images take
    under a minute or two, clips several minutes: call it again while something is still rendering."""
    check_world(world)
    deadline = time.monotonic() + seconds
    while jobs.unfinished(world) and time.monotonic() < deadline:
        time.sleep(1)
    return _text({"still_rendering": jobs.rendering(world), "done": jobs.results(world),
                  "spent_usd": round(costs.total(world), 2)})


class Seen(Target):
    kind: Literal["asset", "reference", "frame", "clip"]


@_tool
def look(
    world: str,
    targets: Annotated[List[Seen], Field(min_length=1, max_length=4)],
    piece: Annotated[Optional[str], Field(description="For frames and clips.")] = None,
) -> CallToolResult:
    """See the images yourself, to judge them against the script and the designs: an asset's variation, the
    references the person added to an asset, a shot's frame, or a clip as a contact sheet (12 frames in order, each
    with its time). Up to 4; fewer are sharper."""
    check_world(world)
    data = piece_routes.get_piece(world, piece) if piece else None
    found: List[tuple[str, Optional[str]]] = []
    for target in targets:
        if target.kind == "reference":
            asset = _asset_target(world, target)
            files = library.reference_files(world, library.reference_holder(asset))
            found += [(f"Reference {number} of {asset['name']}", relative(file))
                      for number, file in enumerate(files, 1)] or [(f"References of {asset['name']}", None)]
            continue
        if target.kind == "asset":
            asset = library.view_asset(world, target.asset_type, _asset_target(world, target)["name"])
            variation = library.variation_named(asset, slugify(target.variation or "") or asset["preferred"])
            path, label = variation and variation["path"], f"{asset['name']} ({variation and variation['name']})"
        elif data is None:
            raise ValueError("Give the piece of these frames and clips.")
        elif target.kind == "frame":
            scene, shot = story.find_shot(data, target.id)
            path, label = shot["final_path"], f"Frame {scene['number']}.{shot['number']}: {shot['action']}"
        else:
            clip = story.find_clip(data, target.id)
            path, label = clip["video_path"], f"Clip {clip['number']}, {clip['duration']} s:\n{clip['text']}"
        found.append((label, path))
    content: List[Any] = []
    for label, path in found:
        if not path:
            content.append(TextContent(type="text", text=f"{label}\n(nothing here yet)"))
            continue
        image = media.for_model(media.media_file(path), media.MAX_BYTES // len(found))
        content += [TextContent(type="text", text=f"{label}\nFull size: {_file(path)}"),
                    ImageContent(type="image", data=base64.b64encode(image).decode(), mime_type="image/jpeg")]
    return CallToolResult(content=content)


def remove(
    world: str,
    what: Literal["world", "piece", "asset", "variation"],
    name: Annotated[Optional[str], Field(description="The piece or the asset.")] = None,
    asset_type: Optional[AssetType] = None,
    variation: Optional[str] = None,
) -> str:
    """Remove a world, a piece, an asset or one variation of it, only when the person asked for it. An asset's tags leave
    every script. Files stay on disk (in a hidden .deleted folder for worlds and pieces), but no tool brings them back."""
    check_world(world)
    if what in ("world", "piece") and jobs.unfinished(world):
        raise ValueError("Something is rendering in this world. Remove it when that is done.")
    if what == "world":
        world_routes.remove_world(world)
    elif not name:
        raise ValueError(f"Say which {what}.")
    elif what == "piece":
        piece_routes.remove_piece(world, name)
    elif asset_type is None:
        raise ValueError("Give the asset_type.")
    elif what == "variation" and not variation:
        raise ValueError("Say which variation.")
    else:
        asset_routes.remove(world, asset_type, slugify(name), variation if what == "variation" else None)
    return f"Removed the {what}."


@apps.tool(resource_uri=APP_URI, visibility=["app"], title="Change an asset's references", annotations=WRITE)
@_tool
def edit_references(world: str, asset_type: AssetType, name: str, add: Optional[str] = None,
                    remove: Optional[str] = None) -> CallToolResult:
    """For the app only: add an uploaded image (base64) to an asset's references, or remove one by its name."""
    check_world(world)
    asset = library.get_asset(world, asset_type, name)
    if asset is None:
        raise ValueError(f"no {asset_type} called {name!r}")
    # A render that ends saves the references it started with, over any change made meanwhile.
    if any(job["kind"] == "variation" and job["unit"] == name for job in jobs.rendering(world)):
        raise ValueError(f"{name!r} is rendering. Change its references when that is done.")
    path = None
    if add is not None:
        if len(library.reference_files(world, library.reference_holder(asset))) >= MAX_UPLOADS:
            raise ValueError(f"An asset takes at most {MAX_UPLOADS} references.")
        try:
            with Image.open(BytesIO(base64.b64decode(add, validate=True))) as image:
                data = media.jpeg(image, media.REFERENCE_SIDE)
        except (UnidentifiedImageError, Image.DecompressionBombError, OSError, ValueError) as exc:
            raise ValueError("That file is not an image that can be read.") from exc
        path = library.references_dir(world) / f"{uuid.uuid4().hex[:8]}-{name}-ref.jpg"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    library.edit_references(world, asset_type, name, add=path, remove=remove)
    return _shown(_world_view(world), "Saved.")


@apps.tool(resource_uri=APP_URI, visibility=["app"], title="Load a file for the app", annotations=READ)
@_tool
def get_media(path: str, offset: Annotated[Optional[int], Field(ge=0)] = None) -> CallToolResult:
    """For the app only: a thumbnail of a file, or, from ``offset``, a piece of the file itself."""
    file = media.media_file(path)
    part = ({"data": base64.b64encode(media.thumbnail(file)).decode(), "next": None} if offset is None
            else media.piece_of_file(file, offset))
    return CallToolResult(content=[TextContent(type="text", text="Loaded.")], structured_content=part)


# --- the server ------------------------------------------------------------------------

def _app_html() -> str:
    """The app as one file: the MCP Apps client goes inside the page, so it loads nothing from elsewhere."""
    folder = Path(__file__).parent
    client = (folder / "ext-apps.js").read_text()
    # Its last statement exports ``App`` under a minified name; an inline script needs it as a global instead.
    head, _, exports = client.rpartition("export{")
    name = re.search(r"([\w$]+) as App\b", exports).group(1)
    client = f"{head}globalThis.App={name};".replace("</script", "<\\/script")
    return (folder / "app.html").read_text().replace("/*EXT_APPS*/", client)


apps.add_html_resource(
    APP_URI, _app_html(), title="World Builder", prefers_border=True,
    csp=ResourceCsp(resource_domains=[access.PUBLIC_URL]) if access.PUBLIC_URL else None,
)

mcp = MCPServer("world-builder", title="World Builder", instructions=INSTRUCTIONS, extensions=[apps],
                log_level="WARNING")
for _fn, _title, _annotations in (
    (save_world, "Save a world", WRITE), (save_assets, "Save assets", WRITE), (save_script, "Save a script", WRITE),
    (edit_piece, "Edit a piece", WRITE), (check_piece, "Check a script", WRITE),
    (wait_for_renders, "Wait for renders", READ), (remove, "Remove", DESTROY),
):
    mcp.add_tool(_tool(_fn), title=_title, annotations=_annotations, structured_output=False)
mcp.add_tool(look, title="Look at images and videos", annotations=READ)

#: ``/mcp`` for the backend's app. Stateless: a restart breaks no conversation. With a key, requests are known by it
#: and may come to any host name; without one, only localhost is answered.
http_app = mcp.streamable_http_app(
    stateless_http=True, json_response=True,
    transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False) if access.API_KEY else None,
)
