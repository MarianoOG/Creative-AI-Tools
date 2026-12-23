"""Characters, objects and locations: create, edit, and generate their variations. Assets live in each world's ``world.json``.

Every image is rendered at high quality by one model (all through Runware):
objects landscape, characters and locations as one wide 3:1 panorama (a
character's sheet has room for a close-up of the face on the right). A
variation is rendered from the asset's preferred image (the design to keep) once
there is one. A location's first image is its ``panorama`` of the whole place,
drawn from the description; its other variations (night, after the storm...) are
named and described freely, drawn from its preferred image like any asset's, and
stay panoramas, so any one of them can be deleted. Locations made before
panoramas keep their first image (``establishing``) until it is regenerated, which
renders it as a panorama. Nothing here removes a file.
"""

from __future__ import annotations

import shutil
import tempfile
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Annotated, Dict, List, Optional, Tuple

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from pydantic import BaseModel

from app.assets import library, story, video
from app.assets.generation import (
    ASPECT_RATIOS, DEFAULT_FINAL_PROVIDER, DEFAULT_PROVIDER, FINAL_PROVIDERS, PRICE_ESTIMATES,
    PANORAMIC_ASSETS, PROVIDERS, generate_image,
)
from app.assets.prompt_manager import (
    ASSET_DIRS, LEGACY_VIEW_CHANGES, STYLES, build_prompt, variation_description,
)
from app.assets.gemini import ELSEWHERE_KINDS, MODEL as GEMINI_MODEL
from app.assets.tagging import CLIP_CHECKS, FRAME_CHECKS, NEEDS_CHARACTERS, TEXT_MODEL
from app.assets.worlds import DEFAULT_WORLD, read_style, slugify, world_dir
from app.routers.common import call, check_world, provider_errors, rendering

router = APIRouter(prefix="/assets", tags=["assets"])

#: How many variations of one asset render at once. Provider rate limits are the ceiling.
PARALLEL_RENDERS = 4


class NewAsset(BaseModel):
    world: str
    asset_type: str
    name: str
    description: str


class AssetEdit(BaseModel):
    world: str
    asset_type: str
    name: str
    new_name: Optional[str] = None
    description: Optional[str] = None
    preferred: Optional[str] = None


class Regenerate(BaseModel):
    world: str
    asset_type: str
    name: str
    #: One variation, or every one when left out.
    variation: Optional[str] = None
    provider: str = DEFAULT_PROVIDER


#: A render job: (variation name, what changes, uploaded references).
Job = Tuple[str, str, List[Path]]


def _check(world: str, asset_type: str, allowed=tuple(ASSET_DIRS)) -> None:
    check_world(world)
    if asset_type not in allowed:
        raise HTTPException(422, f"asset_type must be one of {sorted(allowed)}")


def check_provider(provider: str) -> str:
    """``provider`` if it is a model key, or 422."""
    if provider not in PROVIDERS:
        raise HTTPException(422, f"provider must be one of {sorted(PROVIDERS)}")
    return provider


def _asset(world: str, asset_type: str, name: str) -> Dict:
    asset = library.get_asset(world, asset_type, name)
    if asset is None:
        raise HTTPException(404, f"no {asset_type} called {name!r}")
    return asset


def _stage_uploads(directory: Path, label: str, uploads: List[UploadFile]) -> List[Path]:
    """Write uploaded references into ``directory`` (a temporary folder): they are only kept if the render works."""
    paths = []
    for index, upload in enumerate(uploads):
        # Keep the extension: the data URI sent to Runware takes its image type from it.
        suffix = Path(upload.filename or "").suffix.lower() or ".png"
        path = directory / f"{uuid.uuid4().hex[:8]}-{label}-ref{index + 1}{suffix}"
        path.write_bytes(upload.file.read())
        paths.append(path)
    return paths


def _keep_references(world: str, paths: List[Path]) -> List[Path]:
    """Move references staged for a render that worked into the world's ``references/`` folder,
    so a regenerate can use them again. Ones already there stay where they are."""
    directory = library.references_dir(world)
    directory.mkdir(parents=True, exist_ok=True)
    kept = []
    for path in paths:
        if path.parent != directory:
            path = Path(shutil.move(str(path), directory / path.name))
        kept.append(path)
    return kept


def _anchor(world: str, asset_type: str, asset: Dict, variation: str) -> Optional[Path]:
    """The image a variation is drawn from: the asset's preferred image (for a location, a panorama like every
    one of its variations). Never itself: the preferred image is drawn from the description."""
    name = asset["preferred"]
    source = library.variation_named(asset, name)
    if source and name != variation and (path := library.image_path(world, asset_type, source)).is_file():
        return path
    return None


def _render(world: str, asset_type: str, asset: Dict, variation: str, change: str, provider: str,
            uploads: List[Path]) -> Path:
    """Render one variation of ``asset`` (as ``world.json`` has it now). Raises 502 if the provider fails."""
    style = read_style(world)
    subject = asset["description"] or asset["name"].replace("_", " ")
    anchor = _anchor(world, asset_type, asset, variation)
    options: Dict = {"aspect_ratio": "panorama"} if asset_type in PANORAMIC_ASSETS else {}
    if asset_type == "location" and not anchor:
        # The preferred panorama itself (or one whose preferred image is gone): drawn from the description.
        description = f"{subject}\n\n{change}".strip()
        references, clause = uploads, "location"
    elif asset_type == "location":
        change = change or LEGACY_VIEW_CHANGES.get(variation) or variation.replace("_", " ")
        description = variation_description(subject, variation, change)
        references, clause = [anchor, *uploads], "location_variation"
        options["view"] = "variation"
    elif anchor:
        description = variation_description(subject, variation, change or variation.replace("_", " "))
        references, clause = [anchor, *uploads], "variation"
    else:
        description = f"{subject}\n\n{change}".strip()
        references, clause = uploads, asset_type
    try:
        build_prompt(asset_type, description, style)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    with provider_errors(provider):
        return generate_image(
            world=world, asset_type=asset_type, label=f"{asset['name']}-{variation}", description=description,
            style=style, directory=world_dir(world) / ASSET_DIRS[asset_type], provider=provider,
            references=references, clause=clause, **options,
        )


def _render_and_save(world: str, asset_type: str, name: str, variation: str, change: str, provider: str,
                     uploads: List[Path]) -> Dict:
    asset = _asset(world, asset_type, name)
    path = _render(world, asset_type, asset, variation, change, provider, uploads)
    uploads = _keep_references(world, uploads)
    entry = {
        "name": variation, "description": change, "provider": provider,
        "image": path.name, "references": [p.name for p in uploads],
    }
    return library.put_variation(world, asset_type, name, entry)


def _render_many(world: str, asset_type: str, name: str, jobs: List[Job],
                 provider: str, anchor: Optional[str] = None) -> Dict:
    """Render ``(variation, change, uploads)`` jobs, each saved as it lands.

    The ``anchor`` job (the image the others are drawn from) renders first, on
    its own; if it fails nothing else is tried. The rest render in parallel.
    """
    first = [job for job in jobs if job[0] == anchor]
    rest = [job for job in jobs if job[0] != anchor]

    def render(job: Job) -> Optional[str]:
        variation, change, uploads = job
        try:
            _render_and_save(world, asset_type, name, variation, change, provider, uploads)
        except HTTPException as exc:
            return f"{variation} failed: {exc.detail}"
        return None

    failures = [failure for failure in map(render, first) if failure]
    if not failures and rest:
        with ThreadPoolExecutor(max_workers=PARALLEL_RENDERS) as pool:
            failures = [failure for failure in pool.map(render, rest) if failure]
    return {"asset": library.view_asset(world, asset_type, name), "warning": "; ".join(failures) or None}


@router.get("/options")
def options() -> Dict:
    """What the forms offer. ``styles`` are the presets a new world can start from; ``aspect_ratios`` are for pieces."""
    return {
        "asset_types": list(ASSET_DIRS),
        "styles": STYLES,
        "providers": PROVIDERS,
        "default_provider": DEFAULT_PROVIDER,
        "final_providers": list(FINAL_PROVIDERS),
        "default_final_provider": DEFAULT_FINAL_PROVIDER,
        "price_estimates": PRICE_ESTIMATES,
        "aspect_ratios": list(ASPECT_RATIOS),
        "piece_types": story.PIECE_TYPES,
        "clip_checks": list(CLIP_CHECKS),
        "frame_checks": list(FRAME_CHECKS),
        "frame_checks_need_characters": NEEDS_CHARACTERS,
        "elsewhere_kinds": ELSEWHERE_KINDS,
        "text_model": TEXT_MODEL,
        "asset_list_model": GEMINI_MODEL,
        "default_world": DEFAULT_WORLD,
        "video": {
            "name": video.VIDEO_MODELS[video.DEFAULT_VIDEO_MODEL]["name"],
            "resolution": video.VIDEO_MODELS[video.DEFAULT_VIDEO_MODEL]["resolution"],
            "usd_per_second": video.VIDEO_MODELS[video.DEFAULT_VIDEO_MODEL]["usd_per_second"],
            "durations": list(video.DURATIONS),
            "default_duration": video.DEFAULT_DURATION,
            "max_references": video.MAX_REFERENCES,
        },
    }


@router.get("")
def get_assets(world: str, asset_type: Optional[str] = None) -> Dict:
    """One world's characters, objects and locations, in ``world.json`` order, each with its variations, and where
    each is used (``used_in``: how many shots, or scenes for a location, and in which pieces)."""
    _check(world, asset_type or "character")
    assets = call(library.list_assets, world, asset_type)
    used = story.usage(world)
    for asset in assets:
        tags = used[ASSET_DIRS[asset["asset_type"]]]
        asset["used_in"] = tags.get(asset["name"], {"count": 0, "pieces": []})
        for variation in asset["variations"]:
            variation["used_in"] = tags.get(variation["ref"], {"count": 0, "pieces": []})
    return {"assets": assets}


@router.post("", status_code=201)
def create(body: NewAsset) -> Dict:
    """A new asset: a name and a description, with no images yet."""
    _check(body.world, body.asset_type)
    name = slugify(body.name)
    if not name:
        raise HTTPException(422, "That name has no usable characters - try letters or digits.")
    if not body.description.strip():
        raise HTTPException(422, "Describe the asset.")
    return {"asset": call(library.create_asset, body.world, body.asset_type, name, body.description.strip())}


@router.patch("")
def edit(body: AssetEdit) -> Dict:
    """Rename an asset, change its description, or pick its preferred variation. ``world.json`` only.

    A rename also updates every scene that points at the asset.
    """
    _check(body.world, body.asset_type)
    _asset(body.world, body.asset_type, body.name)
    if body.description is not None and not body.description.strip():
        raise HTTPException(422, "The description must not be empty.")
    name = call(library.edit_asset, body.world, body.asset_type, body.name,
                 new_name=body.new_name, description=body.description, preferred=body.preferred)
    if name != body.name:
        story.rename_references(body.world, ASSET_DIRS[body.asset_type], body.name, name)
    return {"asset": library.view_asset(body.world, body.asset_type, name)}


@router.delete("", status_code=204)
def remove(world: str, asset_type: str, name: str, variation: Optional[str] = None) -> None:
    """Drop an asset (or one of its variations) from ``world.json``, and its tags from every script (a variation's
    tags fall back to the asset's preferred image). Its image files stay in the data folder."""
    _check(world, asset_type)
    if variation:
        call(library.remove_variation, world, asset_type, name, variation)
    else:
        call(library.remove_asset, world, asset_type, name)
    # The scripts stop naming it (restore an older version to get the tags back).
    story.remove_references(world, ASSET_DIRS[asset_type], name, variation)


@router.post("/variations")
def add_variation(
    world: Annotated[str, Form()],
    asset_type: Annotated[str, Form()],
    name: Annotated[str, Form()],
    variation: Annotated[str, Form()] = "",
    description: Annotated[str, Form()] = "",
    provider: Annotated[str, Form()] = DEFAULT_PROVIDER,
    uploads: Annotated[List[UploadFile], File()] = [],
) -> Dict:
    """Generate a named variation of any asset (new clothes, older, broken, night, after the storm...).

    The first one is drawn from the asset's description; later ones from its
    preferred image, with ``description`` saying what changes. A location's
    first variation is always its ``panorama`` (any ``variation`` name is
    ignored); the ones after it are drawn from it and need a ``description`` of
    what is different.
    ``uploads`` are inspiration, kept for regenerating.
    """
    _check(world, asset_type)
    provider = check_provider(provider)
    asset = _asset(world, asset_type, name)
    if asset_type == "location" and not asset["variations"]:
        slug = "panorama"
    else:
        slug = slugify(variation)
    if not slug:
        raise HTTPException(422, "Give the variation a name.")
    if asset_type == "location" and asset["variations"] and not description.strip():
        raise HTTPException(422, "Describe what is different in this variation of the location.")
    # Held from the duplicate check until the render is saved, so two clicks never pay twice.
    with rendering([(world, asset_type, name, slug)], f"{name} ({slug})", world=world,
                   kind="variation", unit=name):
        if library.variation_named(_asset(world, asset_type, name), slug) is not None:
            raise HTTPException(409, f"{name!r} already has a variation called {slug!r}.")
        with tempfile.TemporaryDirectory() as staging:
            # An asset with no image yet may have uploads waiting for this one.
            references = library.reference_files(world, asset) + _stage_uploads(
                Path(staging), f"{name}-{slug}", uploads)
            return {"asset": _render_and_save(world, asset_type, name, slug, description.strip(), provider,
                                              references)}


@router.post("/regenerate")
def regenerate(body: Regenerate) -> Dict:
    """Re-render one variation, or all of them, from the asset's current description and their saved references.

    "All" renders the preferred image
    first, so the others, rendered in parallel after it, are drawn from its new render.
    Each variation points at its new image; the old file stays on disk.
    """
    _check(body.world, body.asset_type)
    provider = check_provider(body.provider)
    asset = _asset(body.world, body.asset_type, body.name)
    first = None
    if body.variation is not None:
        if library.variation_named(asset, body.variation) is None:
            raise HTTPException(404, f"{body.name!r} has no variation called {body.variation!r}")
        names = [body.variation]
    else:
        first = asset["preferred"]
        names = sorted((v["name"] for v in asset["variations"]), key=lambda n: n != first)
        if not names:
            raise HTTPException(409, f"{body.name!r} has no variations yet.")
    variations = [library.variation_named(asset, variation_name) for variation_name in names]
    jobs = [(v["name"], v["description"], library.reference_files(body.world, v)) for v in variations]
    keys = [(body.world, body.asset_type, body.name, n) for n in names]
    with rendering(keys, f"{body.name} ({body.variation or 'all variations'})", world=body.world, kind="variation", unit=body.name):
        return _render_many(body.world, body.asset_type, body.name, jobs, provider, anchor=first)
