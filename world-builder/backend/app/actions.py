"""Everything World Builder can do, as functions. The pages call them through ``POST /api/<name>`` and an AI assistant
through the MCP tools in tools.py, so both do and see the same.

They take and return plain data. A ``ValueError`` is a refusal, worded for the person who reads it; a ``RuntimeError``
is a provider that failed.
"""

import base64
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from typing import Literal

from PIL import Image

from app import checks, pieces, renders, worlds
from app.files import LOCK
from app.fountain import slug
from app.media import jpeg, shown
from app.pieces import create_piece, preview_script, read_version, reprocess, restore_version, save_script
from app.prompts import STYLES
from app.runware import ASPECT_RATIOS, DEFAULT_MODEL, MAX_UPLOADS, MODELS, VIDEO
from app.worlds import KINDS, Kind, create_asset, create_world, read_costs

AspectRatio = Literal[tuple(ASPECT_RATIOS)]
ImageModel = Literal[tuple(MODELS)]
PieceType = Literal["video", "still"]
Target = renders.Target


def options() -> dict:
    """What the forms offer."""
    return {"styles": STYLES, "image_models": {name: model["label"] for name, model in MODELS.items()},
            "default_model": DEFAULT_MODEL, "aspect_ratios": ASPECT_RATIOS, "video": VIDEO, "max_uploads": MAX_UPLOADS,
            "clip_checks": list(checks.CLIP_CHECKS), "frame_checks": list(checks.FRAME_CHECKS),
            "character_checks": list(checks.CHARACTER_CHECKS),
            "build_elsewhere": checks.BUILD_ELSEWHERE}


# --- worlds and assets ----------------------------------------------------------------------------

def list_worlds() -> list[dict]:
    return [{"name": world, "asset_count": sum(len(worlds.read_world(world)[list_]) for list_ in KINDS.values()),
             "piece_count": len(pieces.survey(world)[0])} for world in worlds.list_worlds()]


def view_world(world: str) -> dict:
    """A world with its assets and pieces, what it cost, what is rendering and what to do next."""
    data = worlds.read_world(world)
    summaries, used = pieces.survey(world)
    nowhere = {"count": 0, "pieces": []}
    assets = []
    for kind, list_ in KINDS.items():
        for asset in data[list_]:
            for variation in asset["variations"]:
                variation["media"] = shown(worlds.image_file(world, kind, variation))
                variation["used_in"] = used[list_].get(f"{asset['name']}:{variation['name']}", nowhere)
                design = worlds.image_file(world, kind, {"image": variation["design"]})
                variation["design"] = design and {"name": design.name, "media": shown(design)}
                variation["references"] = [{"name": file.name, "media": shown(file)}
                                           for file in worlds.reference_files(world, variation)]
            assets.append({
                "type": kind, "name": asset["name"], "preferred": asset["preferred"], "variations": asset["variations"],
                "used_in": used[list_].get(asset["name"], nowhere), "media": worlds.preferred(asset)["media"]})
    without_image = [asset["name"] + f" ({variation['name']})" * (variation["name"] != asset["preferred"])
                     for asset in assets for variation in asset["variations"] if not variation["media"]]
    steps = {
        "Write the world's style: nothing renders without it.": not data["style"],
        "Create the characters, locations and objects.": not assets,
        f"Generate an image for {', '.join(without_image)}.": without_image,
        "Write the first piece (an episode).": not summaries,
    }
    return {
        "world": world, "style": data["style"], "context": data["context"], "assets": assets, "pieces": summaries,
        "spent_usd": round(sum(entry["usd"] for entry in read_costs(world)), 2),
        "image_prices": {model: renders.price(world, model, "2K") for model in MODELS},
        "next_steps": [step for step, needed in steps.items() if needed], **render_status(world)}


def render_status(world: str) -> dict:
    """What is rendering in a world, and how the last renders ended."""
    return {"rendering": renders.rendering(world), "last_renders": renders.last_renders(world)}


def _refuse_while_rendering(world: str) -> None:
    if renders.rendering(world):
        raise ValueError("Something is rendering in this world. Do this when it is done.")


def edit_world(world: str, style: str | None = None, context: str | None = None, new_name: str | None = None) -> str:
    """Change what is given; ``style`` can be the name of a preset. Returns the world's (new) name."""
    if not new_name or slug(new_name) == world:
        return worlds.edit_world(world, STYLES.get(style, style), context)
    _refuse_while_rendering(world)
    with LOCK:
        before = pieces.views(world)
        renamed = worlds.edit_world(world, STYLES.get(style, style), context, new_name)
        pieces.follow_world(renamed, before)
    return renamed


def edit_asset(world: str, kind: Kind, name: str, variation: str | None = None, description: str | None = None,
               preferred: str | None = None, new_name: str | None = None) -> str:
    """Change what is given; the description is that of ``variation``, or of the preferred one. A new name is followed in
    every script. Returns the asset's (new) name."""
    if not new_name or slug(new_name) == slug(name):
        return worlds.edit_asset(world, kind, name, variation, description, preferred)
    _refuse_while_rendering(world)  # a render saves its image under the name it started with
    with LOCK:
        before, old = pieces.views(world), worlds.find_asset(worlds.read_world(world), kind, name)["name"]
        renamed = worlds.edit_asset(world, kind, old, variation, description, preferred, new_name)
        pieces.rename_asset(world, kind, old, renamed, before)
    return renamed


def check_character(description: str) -> list[str]:
    """What a character's description leaves out before it is drawn."""
    return checks.character_left_out(description)


def add_reference(world: str, kind: Kind, name: str, image: str, variation: str | None = None) -> str:
    """Add an uploaded image (base64) to a variation of an asset, or to its preferred one. Returns its file name."""
    asset = worlds.find_asset(worlds.read_world(world), kind, name)
    chosen = worlds.find_variation(asset, variation or asset["preferred"])
    limit = MAX_UPLOADS - bool(chosen["based_on"] or chosen["design"])  # the image it is drawn from is sent too
    if len(chosen["references"]) >= limit:
        raise ValueError(f"{asset['name']} ({chosen['name']}) takes at most {limit} references.")
    try:
        with Image.open(BytesIO(base64.b64decode(image, validate=True))) as opened:
            data = jpeg(opened, 2048, 2_000_000)
    except (OSError, ValueError, Image.DecompressionBombError) as error:
        raise ValueError("That file is not an image that can be read.") from error
    file = worlds.save_reference(world, name, data).name
    worlds.edit_references(world, kind, name, chosen["name"], add=file)
    return file


def remove_reference(world: str, kind: Kind, name: str, reference: str, variation: str | None = None) -> None:
    asset = worlds.find_asset(worlds.read_world(world), kind, name)
    worlds.edit_references(world, kind, name, variation or asset["preferred"], remove=reference)


# --- pieces -----------------------------------------------------------------------------------------

def view_piece(world: str, piece: str) -> dict:
    """A piece with its script, scenes, shots and clips, what is current, what is wrong and what to do next."""
    view, status = pieces.view_piece(world, piece), render_status(world)
    return {"world": world, **view,
            "frame_prices": {model: renders.price(world, model, "1K") for model in MODELS},
            **{key: [job for job in jobs if job["piece"] == piece] for key, jobs in status.items()}}


def edit_piece(world: str, piece: str, clips: list[dict] = [], scenes: list[dict] = [], shots: list[dict] = [],
               aspect_ratio: AspectRatio | None = None, type: PieceType | None = None,
               image_model: ImageModel | None = None) -> None:
    pieces.edit_piece(world, piece, clips, scenes, shots, aspect_ratio, type, image_model)


def check_piece(world: str, piece: str, ids: list[str] = []) -> list[str]:
    """Check clips (or a still piece's scenes) before rendering: those given, or every one without a whole check of its
    current text. Returns what failed."""
    view = pieces.view_piece(world, piece)
    units = {unit["id"]: unit for unit in view["clips"] or view["scenes"]}

    def run(unit_id: str) -> list[str]:
        name = units[unit_id].get("title") or units[unit_id].get("heading") or unit_id
        try:
            return [f"{name}: {warning}" for warning in pieces.check(world, piece, unit_id)]
        except (ValueError, RuntimeError) as error:
            return [f"{name}: {error}"]

    for unit_id in ids:
        pieces.find(list(units.values()), unit_id)
    with ThreadPoolExecutor(4) as pool:
        chosen = ids or [unit["id"] for unit in units.values() if unit["shots"]
                         and (not unit["check"] or unit["check"]["again"])]
        return [failure for failures in pool.map(run, chosen) for failure in failures]


def generate(world: str, targets: list[Target], piece: str | None = None, image_model: ImageModel | None = None,
             budget_usd: float | None = None) -> dict:
    """Render assets, frames or clips in the background. Starts nothing when the price is over ``budget_usd``."""
    jobs = renders.plan(world, targets, piece, image_model)
    estimate = sum(job.price for job in jobs)
    if budget_usd is not None and estimate > budget_usd + 0.005:
        raise ValueError(f"This would cost about ${estimate:.2f}, over the budget of ${budget_usd:.2f}. Nothing was "
                         "started. Tell the person the price and ask.")
    renders.start(jobs)
    return {"started": [job.what for job in jobs], "estimate_usd": round(estimate, 2)}


def remove(world: str, piece: str | None = None, kind: Kind | None = None, name: str | None = None,
           variation: str | None = None) -> None:
    """Remove a piece, an asset (``kind`` and ``name``) or one ``variation`` of it; with only ``world``, the world. An
    asset goes with its last variation. The tags of an asset leave every script. The files stay on disk."""
    if not (kind and name) and (kind or name or variation):
        raise ValueError("An asset needs its kind and its name.")
    _refuse_while_rendering(world)
    if kind:
        with LOCK:
            before, asset = pieces.views(world), worlds.find_asset(worlds.read_world(world), kind, name)
            variation = variation and worlds.find_variation(asset, variation)["name"]
            if len(asset["variations"]) == 1:
                variation = None
            worlds.delete_asset(world, kind, asset["name"], variation)
            pieces.forget_asset(world, kind, asset["name"], variation, before)
    elif piece:
        pieces.delete_piece(world, piece)
    else:
        worlds.delete_world(world)


#: What the pages can call.
ACTIONS = {action.__name__: action for action in (
    options, list_worlds, create_world, view_world, render_status, read_costs, edit_world, create_asset, edit_asset,
    check_character, add_reference, remove_reference, create_piece, view_piece, preview_script, save_script, reprocess,
    read_version, restore_version, edit_piece, check_piece, generate, remove,
)}
