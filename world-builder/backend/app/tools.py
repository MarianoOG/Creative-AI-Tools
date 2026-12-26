"""The MCP server at ``/mcp``: World Builder's actions as the steps of a conversation, and the app that shows them.

Each tool is a step of the work (set the world, write, check, generate, look, correct) and takes many items at once.
Tools tied to ``APP_URI`` also show the app (``app.html``): it draws the view, and the assistant reads the same view
without what only a page needs.
"""

import base64
import json
import re
import time
from functools import wraps
from pathlib import Path
from typing import Annotated, Callable, Literal

from mcp.server import MCPServer
from mcp.server.apps import Apps, ResourceCsp
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import CallToolResult, ImageContent, TextContent, ToolAnnotations
from pydantic import BaseModel, Field

from app import actions, media, pieces, renders, worlds
from app.actions import AspectRatio, ImageModel, PieceType, Target
from app.files import media_file
from app.runware import DEFAULT_MODEL, MAX_UPLOADS, MODELS
from app.worlds import Kind

INSTRUCTIONS = """\
World Builder makes videos (or illustrated stills) in worlds with one visual style.

Work in this order, and stop after each step to show the result and ask the person before going on:
1. World: view_world, then save_world (style, context). Every render uses the style.
2. Assets: save_assets (characters, locations, objects), check_character until nothing is left out, generate their \
images, look at them, correct the description, regenerate. Another version of one (older, at night) is a variation: the \
same steps, with its own whole description.
3. Script: write it with save_script, in Fountain. An episode is a "piece".
4. Check: check_piece says what the text leaves out, which assets are missing and what to build in the edit. Fix \
the script and check again until it is right: words are free, renders are not.
5. Key frames (optional for video, the result for stills): generate, look, correct.
6. Video: generate the clips, look at each one, change the text and regenerate only what is wrong.

Rules:
- To show the person a character, location or object, use show_asset: it loads one image. view_world with a name loads \
all of them, so use it to read a world, not to show one asset.
- Renders cost money. Before generate, say what will render and its price, and get a yes. budget_usd is what the \
person agreed to, never your own guess.
- generate returns at once; wait_for_renders says when it is done. A clip takes several minutes.
- After a render, look at it yourself and compare it with the script and the designs. Say honestly what is wrong.
- The person adds reference images with a button in the app (an image attached to the chat cannot reach a tool). \
Look at them (kind "reference") before describing the asset: they are inspiration, the description decides.
- Read next_steps in view_piece to know what comes next.
"""

APP_URI = "ui://world-builder/app.html"
#: A card shows one item, picked with selectors, and has one action (see cards/).
ASSET_CARD = "ui://world-builder/asset.html"
READ = ToolAnnotations(read_only_hint=True, open_world_hint=False)
WRITE = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False)
SPEND = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=True)
DESTROY = ToolAnnotations(read_only_hint=False, destructive_hint=True, open_world_hint=False)

apps = Apps()
_plain_tools = []


def tool(title: str, annotations: ToolAnnotations, app: str | None = None, **options) -> Callable:
    """Register a tool; refusals become errors the assistant can read. ``app``: the address of what shows its result."""
    def register(function: Callable) -> Callable:
        @wraps(function)
        def run(*args, **kwargs):
            try:
                return function(*args, **kwargs)
            except (ValueError, RuntimeError) as error:
                raise ToolError(str(error)) from error
        if app:
            apps.tool(resource_uri=app, title=title, annotations=annotations, **options)(run)
        else:
            _plain_tools.append((run, {"title": title, "annotations": annotations, "structured_output": False}))
        return function
    return register


#: What only the pages use. The assistant reads the ``script`` whole, so scenes and shots do not repeat it.
_FOR_PAGES = {"media", "path", "hash", "text_hash", "text", "silent_text", "dialogue", "start", "end", "line",
              "tags_manual", "unlinked", "needs_ids", "finished"}


def _brief(value):
    if isinstance(value, dict):
        return {key: pieces.excerpt(item) if key == "action" else _brief(item) for key, item in value.items()
                if key not in _FOR_PAGES}
    return [_brief(item) for item in value] if isinstance(value, list) else value


def _text(value) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _show(view: dict, text=None) -> CallToolResult:
    """``view`` for the app to draw, and for the assistant ``text``, or the view in brief."""
    return CallToolResult(content=[TextContent(type="text", text=_text(_brief(view) if text is None else text))],
                          structured_content=view)


def _only(item: dict, *keys: str) -> dict:
    return {key: item[key] for key in keys if key in item}


def _world(world: str) -> dict:
    view = actions.view_world(world)
    return {"view": "world", **view, "asset_price": view["image_prices"][DEFAULT_MODEL], "max_references": MAX_UPLOADS}


def _piece(world: str, piece: str) -> dict:
    return {"view": "piece", **actions.view_piece(world, piece)}


# --- the world -------------------------------------------------------------------------------------

@tool("View a world", READ, app=APP_URI)
def view_world(world: Annotated[str | None, Field(description="Leave out to list the worlds, the style presets and "
                                                  "the image models.")] = None) -> CallToolResult:
    """Show a world: its style, context, assets with their images, pieces (episodes), what it has spent and what to
    do next. Without a name, lists every world."""
    if world:
        return _show(_world(world))
    view = {"view": "worlds", "worlds": actions.list_worlds()}
    return _show(view, view | _only(actions.options(), "styles", "image_models", "aspect_ratios"))


@tool("Save a world", WRITE)
def save_world(
    world: str,
    create: Annotated[bool, Field(description="Make a new world with this name.")] = False,
    style: Annotated[str | None, Field(description="The visual style of every render: line, colour, light, texture. "
                                       "Free text, or the name of a preset.")] = None,
    context: Annotated[str | None, Field(description="Notes on premise, cast and tone. Not for renders.")] = None,
    new_name: str | None = None,
) -> str:
    """Create a world, or change its style, context or name. A new style shows only in new renders."""
    if create:
        world = actions.create_world(world)
    world = actions.edit_world(world, style, context, new_name)
    return _text(_only(actions.view_world(world), "world", "style", "context", "next_steps"))


@tool("Show an asset", READ, app=ASSET_CARD)
def show_asset(
    world: str,
    name: Annotated[str | None, Field(description="Leave out for the first one.")] = None,
    asset_type: Kind | None = None,
    variation: Annotated[str | None, Field(description="Leave out for the preferred one.")] = None,
) -> CallToolResult:
    """Show the person one character, location or object: its image, and a button to generate it. They can switch to
    another one there. To see the image yourself, use look."""
    view = actions.view_world(world)
    found = [asset for asset in view["assets"] if (not name or asset is worlds.called([asset], name))
             and asset_type in (None, asset["type"])]
    if not found:
        raise ValueError(f"no {asset_type or 'asset'} called {name!r}" if name else
                         f"This world has no {asset_type or 'asset'} yet.")
    asset = found[0]
    chosen = worlds.find_variation(asset, variation or asset["preferred"])
    model = chosen["provider"] if chosen["provider"] in MODELS else DEFAULT_MODEL

    def mine(job: dict) -> bool:
        drawn = f"{asset['type']} {chosen['name']}"
        return (job["kind"], job["unit"], job["detail"]) == ("asset", asset["name"], drawn)

    last = next(filter(mine, view["last_renders"]), None)
    return _show({
        "world": world, "assets": [_only(item, "type", "name") for item in view["assets"]],
        "asset": _only(asset, "type", "name", "preferred") | _only(chosen, "description", "media") | {
            "variation": chosen["name"],
            "variations": [item["name"] for item in asset["variations"]]},
        "image_model": model, "model_label": MODELS[model]["label"].partition(" (")[0],
        "price_usd": view["image_prices"][model], "rendering": next(filter(mine, view["rendering"]), None),
        "error": last and last["error"]})


class AssetEdit(BaseModel):
    type: Kind
    name: str
    variation: str | None = Field(None, description="Another version of it (`older`, `night`). A new one is drawn from "
                                  "the image of the preferred one. Leave out for the preferred one.")
    description: str | None = Field(None, description="Everything it looks like, in concrete visual words (not the "
                                    "style, which comes from the world). Required for a new asset or variation, which "
                                    "starts from the preferred one's text with what is different changed in it.")
    preferred: str | None = Field(None, description="The variation scripts use when they name only the asset.")
    new_name: str | None = None


@tool("Save assets", WRITE)
def save_assets(world: str, assets: list[AssetEdit]) -> str:
    """Create or change characters, locations and objects, and their variations, many at once. Free: images come from
    `generate`. One that exists (same type, name and variation) is changed; renaming an asset updates every script."""
    saved, failed = [], []
    for asset in assets:
        try:
            found = worlds.called(worlds.read_world(world)[worlds.KINDS[asset.type]], asset.name)
            is_new = asset.variation and not worlds.called(found["variations"], asset.variation) if found else True
            if is_new and not (asset.preferred or asset.new_name):
                actions.create_asset(world, asset.type, asset.name, asset.description or "",
                                     asset.variation or worlds.FIRST, found and found["preferred"])
            else:
                actions.edit_asset(world, asset.type, asset.name, asset.variation, asset.description, asset.preferred,
                                   asset.new_name)
            saved.append(asset.new_name or asset.name)
        except ValueError as error:
            failed.append(f"{asset.name}: {error}")
    return _text({"saved": saved, "failed": failed, "next_steps": actions.view_world(world)["next_steps"]})


@tool("Check a character", WRITE)
def check_character(
    world: str, name: str,
    variation: Annotated[str | None, Field(description="Leave out for the preferred one.")] = None,
) -> str:
    """Check a character's saved description before paying for its image, nearly free: what it leaves out, such as the
    clothing or the colours."""
    asset = worlds.find_asset(worlds.read_world(world), "character", name)
    description = worlds.find_variation(asset, variation or asset["preferred"])["description"]
    return _text({"text_leaves_out": actions.check_character(description)})


# --- the script -------------------------------------------------------------------------------------

@tool("View a piece", READ, app=APP_URI)
def view_piece(world: str, piece: str) -> CallToolResult:
    """Show a piece (an episode): its script, scenes and shots with their tags and frames, its clips with their
    check, video and next steps, its problems, and what is rendering. The ids here are the ones other tools take."""
    return _show(_piece(world, piece))


@tool("Save a script", WRITE)
def save_script(
    world: str,
    piece: Annotated[str | None, Field(description="The piece to change. Leave out to create one.")] = None,
    text: Annotated[str | None, Field(description="The whole script, in Fountain.")] = None,
    title: Annotated[str, Field(description="For a new piece.")] = "",
    synopsis: Annotated[str, Field(description="For a new piece.")] = "",
    type: Annotated[PieceType, Field(description="For a new piece: clips, or one picture per shot.")] = "video",
    aspect_ratio: Annotated[AspectRatio, Field(description="For a new piece.")] = "landscape",
    restore_version: Annotated[str | None, Field(description="Instead of text: a version from view_piece.")] = None,
    confirm_removals: Annotated[bool, Field(description="Save even if shots or clips that were rendered are removed. "
                                            "Only after the person agreed.")] = False,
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
    if piece and restore_version:
        actions.restore_version(world, piece, restore_version)
        changes = f"restored {restore_version}"
    elif not (text or "").strip():
        raise ValueError("Send the script's text.")
    elif not piece:
        piece, changes = actions.create_piece(world, title, synopsis, aspect_ratio, type, text), "created"
    else:
        changes = actions.preview_script(world, piece, text)["changes"]
        if (changes["frames_removed"] or changes["clips_removed"]) and not confirm_removals:
            return _text({"saved": False, "changes": changes, "why": "This removes shots or clips that were rendered. "
                          "Tell the person, and send it again with confirm_removals if they agree. (restore_version "
                          "brings them back.)"})
        actions.save_script(world, piece, text)
    view = _piece(world, piece)
    return _text({
        "saved": True, "piece": piece, "changes": changes, **_only(view, "problems", "unknown_tags"),
        "shots": len(pieces.shots_of(view)),
        "clips": [_only(clip, "id", "title", "seconds", "spoken_seconds", "price_usd", "next_steps")
                  for clip in view["clips"]]})


class ClipEdit(BaseModel):
    id: str
    seconds: int = Field(description="4 to 30.")


class SceneEdit(BaseModel):
    id: str
    locations: list[str] = Field(description="An asset (`market`) or one variation (`market:night`); empty for none.")


class ShotEdit(BaseModel):
    id: str
    characters: list[str] | None = Field(None, description="All of them: replaces the list. `mara` or `mara:older`.")
    objects: list[str] | None = Field(None, description="All of them: replaces the list.")
    keyframe: bool | None = Field(None, description="Whether its frame is sent as a reference with its clip.")


@tool("Edit a piece", WRITE)
def edit_piece(
    world: str, piece: str, clips: list[ClipEdit] = [], scenes: list[SceneEdit] = [], shots: list[ShotEdit] = [],
    aspect_ratio: AspectRatio | None = None, type: PieceType | None = None,
    image_model: Annotated[ImageModel | None, Field(description="The model of its frames.")] = None,
) -> str:
    """Change what is not in the script: a clip's length, which assets are in a scene or shot (check_piece adds most of
    them on its own), which key frames are sent, and the piece's format. Use the ids from view_piece."""
    actions.edit_piece(world, piece, *([edit.model_dump() for edit in edits] for edits in (clips, scenes, shots)),
                       aspect_ratio, type, image_model)
    view = _brief(_piece(world, piece))
    return _text(_only(view, "type", "aspect_ratio", "image_model", "scenes", "unknown_tags") | {
        "clips": [_only(clip, "id", "seconds", "price_usd", "references", "next_steps") for clip in view["clips"]]})


@tool("Check a script", WRITE)
def check_piece(
    world: str, piece: str,
    ids: Annotated[list[str], Field(description="Clips (or a still piece's scenes) to check. Leave out for every one "
                                    "with no whole check of its current text.")] = [],
) -> str:
    """Check the script before paying for renders, a few seconds, nearly free: tags the assets in each shot, says what
    the text leaves out, which assets the world lacks, and what to build in the edit (voice-over, on-screen text,
    music...). A clip renders only after a check of its current text."""
    failed = actions.check_piece(world, piece, ids)
    view = _brief(_piece(world, piece))
    return _text({"failed": failed, "results": [
        _only(clip, "id", "title", "check", "references", "next_steps") for clip in view["clips"]] or [
        _only(scene, "id", "heading", "check") | {"shots": [
            _only(shot, "id", "number", "characters", "objects", "text_leaves_out") for shot in scene["shots"]]}
        for scene in view["scenes"]]})


# --- renders ------------------------------------------------------------------------------------------

@tool("Generate images and videos", SPEND)
def generate(
    world: str,
    targets: Annotated[list[Target], Field(min_length=1)],
    budget_usd: Annotated[float, Field(description="The most the person agreed to spend on this call.")],
    piece: Annotated[str | None, Field(description="For frames and clips.")] = None,
    image_model: Annotated[ImageModel | None, Field(description="For assets and frames. Leave out for the default, or "
                                                    "the piece's own.")] = None,
) -> str:
    """Render assets, frames or clips. SPENDS MONEY: nothing starts when the estimate is over budget_usd. Something that
    already has an image or video gets a new one (the old file is kept). Renders run in the background: this returns at
    once, and wait_for_renders says when they are done."""
    started = actions.generate(world, targets, piece, image_model, budget_usd)
    return _text(started | {"next": "wait_for_renders, then look at each result. show_asset shows the person an asset."})


@tool("Wait for renders", READ)
def wait_for_renders(
    world: str,
    seconds: Annotated[int, Field(ge=0, le=200, description="How long to wait at most. Some clients end a call after "
                                  "a minute.")] = 45,
) -> str:
    """Wait until everything rendering in the world is done, or the time is up, and say how each one ended. Images take
    under a minute or two, clips several minutes: call it again while something is still rendering."""
    deadline = time.monotonic() + seconds
    worlds.world_folder(world)  # refuses a world that does not exist
    while renders.rendering(world) and time.monotonic() < deadline:
        time.sleep(1)
    return _text(_brief(actions.render_status(world)) | _only(actions.view_world(world), "spent_usd"))


class Seen(Target):
    kind: Literal["asset", "reference", "frame", "clip"]


@tool("Look at images and videos", READ)
def look(
    world: str,
    targets: Annotated[list[Seen], Field(min_length=1, max_length=4)],
    piece: Annotated[str | None, Field(description="For frames and clips.")] = None,
) -> CallToolResult:
    """See the images yourself, to judge them against the script and the designs: an asset's variation, the references
    the person added to an asset, a shot's frame, or a clip as a contact sheet (12 frames in order, each with its
    time). Each comes with where the person can open it full size. Up to 4; fewer are sharper."""
    view = actions.view_piece(world, piece) if piece else None
    found = []
    for target in targets:
        if target.kind in ("asset", "reference"):
            if not target.asset_type:
                raise ValueError(f"Give the asset_type of {target.id!r}.")
            asset = worlds.find_asset(worlds.read_world(world), target.asset_type, target.id)
            variation = worlds.find_variation(asset, target.variation or asset["preferred"])
            if target.kind == "reference":
                files = worlds.reference_files(world, variation) or [None]
                found += [(f"Reference {number} of {asset['name']} ({variation['name']})", file)
                          for number, file in enumerate(files, 1)]
                continue
            found.append((f"{asset['name']} ({variation['name']})",
                          worlds.image_file(world, target.asset_type, variation)))
            continue
        if not view:
            raise ValueError("Give the piece of these frames and clips.")
        if target.kind == "frame":
            item = pieces.find(pieces.shots_of(view), target.id)
            label = f"Frame {item['number']}: {item['action']}"
        else:
            item = pieces.find(view["clips"], target.id)
            label = f"Clip {item['number']}, {item['seconds']} s:\n{item['text']}"
        found.append((label, item["media"] and media_file(item["media"]["path"])))
    content = []
    for label, file in found:
        if not file:
            content.append(TextContent(type="text", text=f"{label}\n(nothing here yet)"))
            continue
        # Base64 takes a third more, and all of them share one result.
        image = media.picture(file, 1600, media.MAX_BYTES // len(found), sheet=True)
        content += [TextContent(type="text", text=f"{label}\nFull size: {media.shown(file)['url'] or file}"),
                    ImageContent(type="image", data=base64.b64encode(image).decode(), mime_type="image/jpeg")]
    return CallToolResult(content=content)


@tool("Remove", DESTROY)
def remove(world: str, what: Literal["world", "piece", "asset", "variation"],
           name: Annotated[str | None, Field(description="The piece or the asset.")] = None,
           asset_type: Kind | None = None, variation: str | None = None) -> str:
    """Remove a world, a piece, an asset or one variation of it, only when the person asked for it. An asset's tags
    leave every script. Files stay on disk (in a hidden .deleted folder for worlds and pieces), but no tool brings them
    back."""
    needed = {"piece": [name], "asset": [name, asset_type], "variation": [name, asset_type, variation]}
    if not all(needed.get(what, [])):
        raise ValueError(f"Say which {what}: its name, and for an asset its type.")
    if what in ("world", "piece"):
        actions.remove(world, piece=name if what == "piece" else None)
    else:
        actions.remove(world, kind=asset_type, name=name, variation=variation if what == "variation" else None)
    return f"Removed the {what}."


# --- for the app only ----------------------------------------------------------------------------------

@tool("Change an asset's references", WRITE, app=APP_URI, visibility=["app"])
def edit_references(world: str, asset_type: Kind, name: str, variation: str | None = None, add: str | None = None,
                    remove: str | None = None) -> CallToolResult:
    """For the app only: add an uploaded image (base64) to the references of an asset's variation, or remove one by its
    name."""
    if add:
        actions.add_reference(world, asset_type, name, add, variation)
    if remove:
        actions.remove_reference(world, asset_type, name, remove, variation)
    return _show(_world(world), "Saved.")


@tool("Load a file for the app", READ, app=APP_URI, visibility=["app"])
def get_media(path: str, offset: Annotated[int | None, Field(ge=0)] = None,
              side: Annotated[int, Field(ge=64, le=1600)] = 640) -> CallToolResult:
    """For the app only: a thumbnail of a file, at most ``side`` pixels long, or, from ``offset``, a part of the file
    itself."""
    file = media_file(path)
    part = media.part_of(file, offset) if offset is not None else {
        "data": base64.b64encode(media.picture(file, side)).decode(), "next": None}
    return _show(part, "Loaded.")


# --- the server -----------------------------------------------------------------------------------------

def _app_html(page: str = "app.html", card: str | None = None) -> str:
    """The app, or a ``card`` in its shell, as one file: the MCP Apps client goes inside the page, so it loads nothing
    from elsewhere."""
    folder = Path(__file__).parent
    client = (folder / "ext-apps.js").read_text()
    # Its last statement exports ``App`` under a minified name; an inline script needs it as a global instead.
    head, _, exports = client.rpartition("export{")
    name = re.search(r"([\w$]+) as App\b", exports).group(1)
    client = f"{head}globalThis.App={name};".replace("</script", "<\\/script")
    script = (folder / "cards" / card).read_text() if card else ""
    return (folder / page).read_text().replace("/*EXT_APPS*/", client).replace("/*CARD*/", script)


apps.add_html_resource(APP_URI, _app_html(), title="World Builder", prefers_border=True,
                       csp=ResourceCsp(resource_domains=[media.PUBLIC_URL]) if media.PUBLIC_URL else None)
apps.add_html_resource(ASSET_CARD, _app_html("cards/shell.html", "asset.js"), title="Asset", prefers_border=False)
mcp = MCPServer("world-builder", title="World Builder", instructions=INSTRUCTIONS, extensions=[apps],
                log_level="WARNING")
for function, options in _plain_tools:
    mcp.add_tool(function, **options)

#: Stateless: a restart breaks no conversation. With a key, requests are known by it and may come to any host name;
#: without one, only localhost is answered.
http_app = mcp.streamable_http_app(
    stateless_http=True, json_response=True,
    transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False) if media.API_KEY else None)
