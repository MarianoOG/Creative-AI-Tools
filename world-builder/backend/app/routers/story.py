"""Pieces of a world: their Fountain scripts, saving them, checking clips and scenes, and rendering frames and clips."""

from __future__ import annotations

from typing import Callable, Dict, List, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.assets import library, story, video
from app.assets.generation import (
    ASPECT_RATIOS, FINAL_PROVIDERS, FINAL_QUALITY, FINAL_RESOLUTION, generate_image,
)
from app.assets.prompt_manager import ASSET_DIRS
from app.assets.worlds import read_style, read_world
from app.routers.common import call, check_world, provider_errors, rendering
from app.settings import resolve

router = APIRouter(prefix="/worlds/{world}/pieces", tags=["story"])


class NewPiece(BaseModel):
    title: str
    synopsis: str = ""
    aspect_ratio: str = "landscape"
    #: ``video`` or ``still`` (a key of ``story.PIECE_TYPES``).
    type: str = "video"


class ScriptText(BaseModel):
    #: The script as the editor shows it (the app's notes, if any, are ignored).
    text: str


class Settings(BaseModel):
    aspect_ratio: Optional[str] = None
    final_provider: Optional[str] = None
    type: Optional[str] = None


class ShotEdit(BaseModel):
    characters: Optional[List[str]] = None
    objects: Optional[List[str]] = None
    #: Whether the shot's frame is sent as a key frame with its clip.
    keyframe: Optional[bool] = None


class SceneEdit(BaseModel):
    locations: List[str]


class ClipEdit(BaseModel):
    duration: int


class Version(BaseModel):
    version: str


class FinalFrame(BaseModel):
    #: The frame's model (a key of ``generation.MODELS``); the piece's last one when left out.
    provider: Optional[str] = None


@router.get("")
def get_pieces(world: str) -> Dict:
    """Every piece of the world with its title, type and size."""
    check_world(world)
    return {"pieces": call(story.list_summaries, world)}


@router.post("", status_code=201)
def post_piece(world: str, body: NewPiece) -> Dict:
    """A new piece: a title, a synopsis, an aspect ratio and a type, and a sample scene to write over."""
    check_world(world)
    if not body.title.strip():
        raise HTTPException(422, "Give the piece a title.")
    if body.aspect_ratio not in ASPECT_RATIOS:
        raise HTTPException(422, f"aspect_ratio must be one of {list(ASPECT_RATIOS)}")
    return {"name": call(story.create_piece, world, body.title, body.synopsis, body.aspect_ratio, body.type)}


@router.delete("/{piece}", status_code=204)
def remove_piece(world: str, piece: str) -> None:
    """Hides the piece with every file in it."""
    check_world(world)
    call(story.delete_piece, world, piece)


@router.get("/{piece}")
def get_piece(world: str, piece: str) -> Dict:
    """The piece: its text (without the app's notes), scenes, shots and clips with their tags, files and checks."""
    check_world(world)
    return call(story.read_piece, world, piece)


@router.post("/{piece}/preview")
def preview(world: str, piece: str, body: ScriptText) -> Dict:
    """What saving ``text`` would change, its lint and its screenplay preview. Nothing is written; no AI."""
    check_world(world)
    return call(story.preview, world, piece, body.text)


@router.put("/{piece}/text")
def put_text(world: str, piece: str, body: ScriptText) -> Dict:
    """Save the edited script. Ids carry over to the sections, scenes and shots they match. The previous file is
    kept as a version. No model is called."""
    check_world(world)
    return call(story.save_text, world, piece, body.text)


@router.get("/{piece}/reprocess")
def reprocess_preview(world: str, piece: str) -> Dict:
    """What Reprocess would fill in."""
    check_world(world)
    return call(story.reprocess_preview, world, piece)


@router.post("/{piece}/reprocess")
def reprocess(world: str, piece: str) -> Dict:
    """Read the file as it is on disk and give what has no id one."""
    check_world(world)
    return call(story.reprocess, world, piece)


@router.patch("/{piece}")
def patch_settings(world: str, piece: str, body: Settings) -> Dict:
    check_world(world)
    return call(story.set_settings, world, piece, body.aspect_ratio, body.final_provider, body.type)


@router.patch("/{piece}/shots/{shot}")
def patch_shot(world: str, piece: str, shot: str, body: ShotEdit) -> Dict:
    """A shot's tags (set by hand from then on) or whether its frame is a key frame of its clip."""
    check_world(world)
    return call(story.set_shot, world, piece, shot, characters=body.characters, objects=body.objects,
                keyframe=body.keyframe)


@router.patch("/{piece}/scenes/{scene}")
def patch_scene(world: str, piece: str, scene: str, body: SceneEdit) -> Dict:
    """A scene's locations, set by hand from then on."""
    check_world(world)
    return call(story.set_scene, world, piece, scene, body.locations)


@router.patch("/{piece}/clips/{clip}")
def patch_clip(world: str, piece: str, clip: str, body: ClipEdit) -> Dict:
    """A clip's length, in seconds."""
    check_world(world)
    return call(story.set_clip, world, piece, clip, body.duration)


def _exists(world: str, piece: str, find: Callable, unit: str) -> None:
    """Answer 404 when the piece has no such clip or scene."""
    try:
        find(story.read_piece(world, piece), unit)
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(404, str(exc)) from exc


@router.post("/{piece}/clips/{clip}/check")
def check_clip(world: str, piece: str, clip: str) -> Dict:
    """Check a clip before rendering it: Jev tags its shots and asks its readiness questions, Gemini lists the
    assets the world is missing and what to build elsewhere. A clip renders only after a check of its current text."""
    check_world(world)
    _exists(world, piece, story.find_clip, clip)
    with rendering([(world, piece, clip, "check")], "This clip's check", world=world, piece=piece, kind="check",
                   unit=clip), provider_errors("check"):
        return call(story.check, world, piece, "clip", clip)


@router.post("/{piece}/scenes/{scene}/check")
def check_scene(world: str, piece: str, scene: str) -> Dict:
    """Check a scene before drawing its frames: Jev tags it and asks what each shot's picture needs, Gemini lists
    the assets the world is missing and what to build elsewhere."""
    check_world(world)
    _exists(world, piece, story.find_scene, scene)
    with rendering([(world, piece, scene, "check")], "This scene's check", world=world, piece=piece, kind="check",
                   unit=scene), provider_errors("check"):
        return call(story.check, world, piece, "scene", scene)


@router.get("/{piece}/versions")
def get_versions(world: str, piece: str) -> Dict:
    check_world(world)
    return {"versions": call(story.list_versions, world, piece)}


@router.get("/{piece}/versions/{version}")
def get_version(world: str, piece: str, version: str) -> Dict:
    check_world(world)
    return {"text": call(story.read_version, world, piece, version)}


@router.post("/{piece}/versions/restore")
def restore_version(world: str, piece: str, body: Version) -> Dict:
    """Make a kept version the script again (the current one is kept as a version first)."""
    check_world(world)
    return call(story.restore_version, world, piece, body.version)


def _cast_line(assets: Dict[str, Dict], reference: str, asset_type: str, has_image: bool) -> str:
    """One line of a shot's cast: the asset's name, plus its description (and the variation's change if one is
    named) only when it has no image yet. An image already shows the design; its words would only add noise."""
    name, _, variation = reference.partition(":")
    label = f"{name.replace('_', ' ')} ({asset_type})"
    if has_image:
        return label
    asset = assets.get(name, {})
    parts = [asset.get("description", "").strip()]
    change = next((v["description"] for v in asset.get("variations", []) if v["name"] == variation), "")
    if change.strip():
        parts.append(f"{variation}: {change.strip()}")
    details = ". ".join(part for part in parts if part)
    return f"{label}: {details}" if details else label


def _cast(world: str, scene: Dict, shot: Dict) -> List[str]:
    """One line per character, location and object tagged on the shot (locations on its scene), in that order:
    its name, and its description only if it has no image yet."""
    world_data = read_world(world)
    tagged = story.references(scene, shot)
    cast = []
    for asset_type, folder in ASSET_DIRS.items():
        assets = {asset["name"]: asset for asset in world_data[folder]}
        images = library.reference_paths(world, asset_type)
        cast += [_cast_line(assets, reference, asset_type, reference in images) for reference in tagged[folder]]
    return cast


def _final_references(world: str, scene: Dict, shot: Dict) -> tuple[List, List[str]]:
    """A frame's references: the design of each asset tagged on the shot, with one label per image."""
    paths, labels = [], []
    tagged = story.references(scene, shot)
    for asset_type, folder in ASSET_DIRS.items():
        designs = library.reference_paths(world, asset_type)
        for reference in tagged[folder]:
            if reference in designs and designs[reference] not in paths:
                paths.append(designs[reference])
                labels.append(story._reference_label(asset_type, reference, designs[reference]))
    return paths, labels


def _style(world: str) -> str:
    style = read_style(world)
    if not style:
        raise HTTPException(422, "This world has no style yet - write one in World settings (the gear beside the world picker).")
    return style


@router.post("/{piece}/shots/{shot}/generate")
def generate_shot(world: str, piece: str, shot: str, body: Optional[FinalFrame] = None) -> Dict:
    """Render a shot's frame, replacing the one it had (whose file stays on disk).

    It uses one of the Runware image models (the GPT ones at medium quality) at 1K, in the piece's aspect ratio
    and the world's style. It is sent the design of every character and object tagged on the shot and every
    location tagged on its scene, their names (and descriptions only for those with no image), the scene's
    heading and the shot's action (not its dialogue). In a still piece the frame is the picture; in a video
    piece it is a key frame its clip can be sent.
    """
    body = body or FinalFrame()
    check_world(world)
    view = call(story.read_piece, world, piece)
    try:
        scene_data, shot_data = story.find_shot(view, shot)
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc
    if not (scene_data["heading"] + shot_data["action"]).strip():
        raise HTTPException(422, "Describe the shot before generating it.")
    description = story.frame_description(scene_data, shot_data, _cast(world, scene_data, shot_data), view["type"])
    style = _style(world)
    provider = body.provider or view["final_provider"]
    if provider not in FINAL_PROVIDERS:
        raise HTTPException(422, f"a frame's provider must be one of {list(FINAL_PROVIDERS)}")
    references, labels = _final_references(world, scene_data, shot_data)
    if labels:
        description += "\n\nReference images, in order:\n" + "\n".join(
            f"{number}. {label}" for number, label in enumerate(labels, start=1)
        )
    label = f"Shot {scene_data['number']}.{shot_data['number']}'s frame"
    with rendering([(world, piece, shot, "final")], label, world=world, piece=piece, kind="frame", unit=shot), \
            provider_errors(provider):
        path = generate_image(
            world, "final", f"{shot}-final", description, style, story.shots_dir(world, piece),
            provider=provider, references=references, clause="final", aspect_ratio=view["aspect_ratio"],
            quality=FINAL_QUALITY, resolution=FINAL_RESOLUTION,
        )
    return story.set_shot_final(world, piece, shot, path, provider)


@router.post("/{piece}/clips/{clip}/video")
def generate_clip(world: str, piece: str, clip: str) -> Dict:
    """Render a clip, replacing the video it had (whose file stays on disk).

    MAGI-2 at 1080p (in the piece's aspect ratio) renders the clip's length from its reference images (every
    asset tagged on its shots and scenes, and its key frames, at most 10) and its text (scene headings and
    summaries, each shot's action; not dialogue), with the world's style. It cuts between the shots as the text
    goes. No dialogue or voices. Refused until the clip has a check of its current text.
    """
    check_world(world)
    try:
        clip_data = call(story.clip_for_render, world, piece, clip)
    except HTTPException as exc:
        raise HTTPException(404, exc.detail) from exc
    if not clip_data["shot_count"]:
        raise HTTPException(422, "This clip has no shots yet.")
    if clip_data["check"] is None:
        raise HTTPException(409, "Check this clip first: its text changed since its last check, or it has none.")
    if len(clip_data["references"]) > video.MAX_REFERENCES:
        raise HTTPException(422, f"MAGI-2 takes at most {video.MAX_REFERENCES} reference images; this clip has "
                            f"{len(clip_data['references'])}. Untick key frames or remove tags.")
    style = _style(world)
    view = call(story.read_piece, world, piece)
    paths = [resolve(ref["path"]) for ref in clip_data["references"]]
    labels = [ref["label"] for ref in clip_data["references"]]
    label = f"Clip {clip_data['number']} ({clip_data['title']}, {clip_data['duration']} s)"
    with rendering([(world, piece, clip, "video")], label, world=world, piece=piece, kind="video", unit=clip), \
            provider_errors("runware"):
        path = video.generate_video(
            world, f"{clip}-clip", clip_data["prompt_text"], labels, paths, style, story.clips_dir(world, piece),
            duration=clip_data["duration"], ratio=ASPECT_RATIOS[view["aspect_ratio"]],
        )
    return story.set_clip_video(world, piece, clip, path, clip_data["_video_hash"])
