"""Pieces: a Fountain script each, plus what was generated for it. A piece is a **video** or a **still** piece.

    <world>/pieces/<piece>/script.fountain    the story: the source of truth for every word and the order
    <world>/pieces/<piece>/piece.json         its type, settings and what was generated, by id
    <world>/pieces/<piece>/shots/             the shots' frames (and videos from before clips)
    <world>/pieces/<piece>/clips/             the clips' videos
    <world>/pieces/<piece>/.versions/         the script before each save, reprocess or restore

The script is plain Fountain (see :mod:`fountain`): scene headings are places,
each action paragraph is a **shot**, and in a video piece its deepest sections
(``# ...``) are its **clips**: one video each, of 4 to 30 seconds, made of the
shots under it (a piece with no section is one clip). A still piece is made of
its shots' frames. The app's hidden notes hold the ids of every section, scene
and shot, and the tags (a scene's location; a shot's characters and objects).

**piece.json** holds what cannot be written in a screenplay::

    {"type": "video", "aspect_ratio": "landscape", "final_provider": "nano-banana",
     "shots": {"a3f9c2": {"final": "shots/1a2b3c4d-a3f9c2-final.jpg", "final_hash": "...",
                          "keyframe": true, "tags_manual": false, "check": {"hash": "...", "missing": [...]}}},
     "scenes": {"k7q2d8": {"tags_manual": false, "check": {"hash": "...", "assets": {...}}}},
     "clips": {"c41b07": {"duration": 12, "video": "clips/9a8b7c6d-c41b07-clip.mp4", "video_hash": "...",
                          "check": {"hash": "...", "missing": [...], "assets": {...}}}}}

**Check** (:func:`check`) runs right before anything is generated, on one clip
(video) or one scene (still): Jev (:mod:`tagging`) adds the tags it finds and
asks a few readiness questions, and Gemini (:mod:`gemini`) lists the assets the
world is missing and what to build elsewhere. A clip renders only once it has
a check of its current text. Saving the script calls no model.

An entry stays in ``piece.json`` when its shot or clip leaves the script, so
restoring an older version links its files again. ``final_hash`` and
``video_hash`` are fingerprints of what a frame or clip was made from, so one
made before its shot or clip changed is flagged stale.

Episodes (the ``episodes/`` folder and ``episode.json`` of older versions) are
renamed to pieces on first read, and are video pieces; nothing is removed.
Episodes from before Fountain (a ``script.json``) are converted on first read,
keeping every frame and video; the ``script.json`` stays on disk.
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import shutil
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from PIL import Image

from app.assets import fountain, gemini, sync, tagging
from app.assets.generation import ASPECT_RATIOS, DEFAULT_FINAL_PROVIDER, FINAL_PROVIDERS
from app.assets.library import reference_paths
from app.assets.video import DEFAULT_DURATION, DURATIONS, MAX_REFERENCES, VIDEO_MODELS, DEFAULT_VIDEO_MODEL
from app.assets.worlds import (
    child_dir, existing_dir, move_to_deleted, new_child_dir, read_world, subfolders, world_dir, write_json,
)
from app.settings import relative

SCRIPT_FILE = "script.fountain"
PIECE_FILE = "piece.json"
LEGACY_META_FILE = "episode.json"
LEGACY_SCRIPT_FILE = "script.json"
SHOTS_DIR = "shots"
CLIPS_DIR = "clips"
VERSIONS_DIR = ".versions"

#: What a piece can be, as the pages name it. A video piece renders clips; a still piece, one image per shot.
PIECE_TYPES = {"video": "Video", "still": "Still"}

#: Note key -> the world folder its names refer to.
TAG_FOLDERS = {"loc": "locations", "chars": "characters", "objs": "objects"}
#: Asset type -> world folder, in the order references are listed.
REFERENCE_TYPES = {"character": "characters", "location": "locations", "object": "objects"}

#: The id of the one clip of a video piece that has no sections.
WHOLE_PIECE = "piece"

#: Words of dialogue a narrator says in a second, to tell whether a clip is long enough for its lines.
WORDS_PER_SECOND = 2.5

#: New pieces start from these, so the syntax is in front of the writer. Placeholders only: no story, and no
#: character name, which the world check would flag.
_SCENE = """INT. PLACE - TIME OF DAY

= One line on what this scene is about.

What we see first: who or what, how close, and what happens.

[[Dialogue goes right under its shot: the character's name in capitals on one line, what they say on the next.]]

The next shot.
"""
TEMPLATES = {
    "video": "# First clip\n\n[[A section (#) starts a clip: one video of up to 30 seconds, cut between its shots. "
             "A piece without sections is one clip.]]\n\n" + _SCENE,
    "still": _SCENE,
}

#: Held across each read-change-write of a piece, so parallel renders never drop each other's files.
_lock = threading.RLock()


# --- folders and files ----------------------------------------------------------

def pieces_dir(world: str) -> Path:
    """The world's pieces. An ``episodes/`` folder from before pieces is renamed to it (nothing is removed)."""
    directory = world_dir(world) / "pieces"
    legacy = world_dir(world) / "episodes"
    if legacy.is_dir() and not directory.exists():
        legacy.rename(directory)
    return directory


def piece_dir(world: str, piece: str) -> Path:
    return child_dir(pieces_dir(world), piece, "piece")


def shots_dir(world: str, piece: str) -> Path:
    return piece_dir(world, piece) / SHOTS_DIR


def clips_dir(world: str, piece: str) -> Path:
    return piece_dir(world, piece) / CLIPS_DIR


def _meta_path(directory: Path) -> Path:
    """``piece.json``; an ``episode.json`` from before pieces is renamed to it first."""
    path, legacy = directory / PIECE_FILE, directory / LEGACY_META_FILE
    if legacy.is_file() and not path.exists():
        legacy.rename(path)
    return path


def list_pieces(world: str) -> List[str]:
    """Every piece, newest first (by when it was created; ties, and equal times, by name, last first)."""
    names = sorted(subfolders(pieces_dir(world)), key=_natural, reverse=True)
    return sorted(names, key=lambda name: _created(world, name), reverse=True)


def _created(world: str, piece: str) -> str:
    """When the piece was created (UTC, ISO 8601): from ``piece.json``, or, for one made before that was kept,
    the oldest file in its folder (scripts are rewritten on save, but older files stay)."""
    directory = piece_dir(world, piece)
    try:
        created = json.loads(_meta_path(directory).read_text()).get("created")
    except (OSError, ValueError, AttributeError):
        created = None
    if isinstance(created, str):
        return created
    times = [path.stat().st_mtime for path in directory.rglob("*") if path.is_file()]
    return datetime.fromtimestamp(min(times), timezone.utc).isoformat() if times else ""


def _natural(name: str) -> list:
    return [int(part) if part.isdigit() else part for part in re.split(r"(\d+)", name)]


def _new_id(taken: set) -> str:
    while True:
        candidate = secrets.token_hex(3)
        if candidate not in taken:
            taken.add(candidate)
            return candidate


def _entries(raw: Any) -> Dict[str, Dict]:
    return {str(key): value for key, value in (raw or {}).items() if isinstance(value, dict)}


def _clean_meta(raw: Dict) -> Dict:
    final_provider = raw.get("final_provider")
    meta = {"created": raw["created"]} if isinstance(raw.get("created"), str) else {}
    return {
        **meta,
        "type": raw.get("type") if raw.get("type") in PIECE_TYPES else "video",
        "aspect_ratio": raw.get("aspect_ratio") if raw.get("aspect_ratio") in ASPECT_RATIOS else "landscape",
        "final_provider": final_provider if final_provider in FINAL_PROVIDERS else DEFAULT_FINAL_PROVIDER,
        "shots": _entries(raw.get("shots")),
        "scenes": _entries(raw.get("scenes")),
        "clips": _entries(raw.get("clips")),
    }


def _read(world: str, piece: str) -> Tuple[str, Dict]:
    """The script's text (with the app's notes) and ``piece.json``, converting an older episode first."""
    directory = existing_dir(piece_dir(world, piece), "piece")
    script = directory / SCRIPT_FILE
    if not script.is_file():
        _migrate(directory)
    meta_path = _meta_path(directory)
    meta = json.loads(meta_path.read_text()) if meta_path.is_file() else {}
    return script.read_text(), _clean_meta(meta)


def _write_meta(world: str, piece: str, meta: Dict) -> None:
    write_json(piece_dir(world, piece) / PIECE_FILE, _clean_meta(meta))


def _write_text(world: str, piece: str, text: str, keep_version: bool = True) -> None:
    """Write the script, keeping the one it replaces in ``.versions/`` (if it changed)."""
    directory = piece_dir(world, piece)
    path = directory / SCRIPT_FILE
    if keep_version and path.is_file() and path.read_text() != text:
        versions = directory / VERSIONS_DIR
        versions.mkdir(exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
        shutil.copy2(path, versions / f"{stamp}.fountain")
    temporary = path.with_name(f".{path.name}.{secrets.token_hex(4)}.tmp")
    temporary.write_text(text)
    temporary.replace(path)


def _hash(data: Any) -> str:
    return hashlib.sha1(json.dumps(data).encode()).hexdigest()[:16]


# --- clips: which shots each section holds ------------------------------------------

def clip_level(parsed: Dict) -> Optional[int]:
    """The section level that makes clips: the deepest one used (``#`` is 1). ``None`` with no sections."""
    levels = [section["level"] for section in parsed["sections"]]
    return max(levels) if levels else None


def shot_owners(parsed: Dict) -> List[Optional[int]]:
    """For each shot, in story order, the index (in ``parsed["sections"]``) of the clip section it is under:
    the last one above it, or the first one for shots above every section. ``None`` with no sections."""
    level = clip_level(parsed)
    if level is None:
        return [None for scene in parsed["scenes"] for _ in scene["shots"]]
    clips = [(index, section["line"]) for index, section in enumerate(parsed["sections"]) if section["level"] == level]
    owners = []
    for scene in parsed["scenes"]:
        for shot in scene["shots"]:
            above = [index for index, line in clips if line < shot["start"]]
            owners.append(above[-1] if above else clips[0][0])
    return owners


# --- reading -----------------------------------------------------------------

def fingerprint(scene: Dict, shot: Dict) -> str:
    """What a shot's frame is drawn from: if this changes, the frame is stale. Dialogue is not drawn, so it is left out."""
    return _hash([scene["heading"], scene["summary"], scene["locations"], shot["action"], shot["characters"],
                  shot["objects"]])


def _shot_text_hash(shot: Dict) -> str:
    """Changes with a shot's words and with the questions asked of it."""
    return _hash([fountain.shot_text(shot), list(tagging.FRAME_CHECKS)])


def _file(world: str, piece: str, name: Optional[str]) -> Optional[str]:
    """A file's data-relative path, ``None`` if it is not on disk."""
    if not name:
        return None
    path = piece_dir(world, piece) / name
    return relative(path) if path.is_file() else None


def _excerpt(text: str, limit: int = 120) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit - 3].rstrip() + "..."


def unit_text(parts: List[Tuple[Dict, List[Dict]]], dialogue: bool = True, title: str = "") -> str:
    """A clip's or scene's words as Fountain: ``parts`` is each scene with the shots of it in the unit. Without
    ``dialogue``, the lines said are left out (for the video model, which makes no voices yet)."""
    lines = [f"# {title}", ""] if title else []
    for scene, shots in parts:
        lines += [scene["heading"], ""]
        if scene["summary"]:
            lines += [f"= {line}" for line in scene["summary"].split("\n")] + [""]
        for shot in shots:
            lines += [shot["action"], ""]
            if dialogue:
                for said in shot["dialogue"]:
                    lines.append(said["cue"])
                    if said["parenthetical"]:
                        lines.append(said["parenthetical"])
                    lines += [said["text"], ""]
    return "\n".join(lines).strip()


def _is_panorama(path: Path) -> bool:
    """Whether a location image is a wide panorama (wider than 2:1) rather than an older single view."""
    try:
        with Image.open(path) as image:
            return image.width > 2 * image.height
    except OSError:
        return False


def _reference_label(asset_type: str, reference: str, path: Path) -> str:
    name = reference.replace(":", " ").replace("_", " ")
    if asset_type == "location":
        kind = ("location panorama: the whole place; frame each shot on the part that fits" if _is_panorama(path)
                else "location design")
    else:
        kind = f"{asset_type} design"
    return f"{name} ({kind})"


def _references(parts: List[Tuple[Dict, List[Dict]]], images: Dict[str, Dict[str, Path]],
                keyframes: bool) -> Tuple[List[Dict], List[str]]:
    """A clip's reference images, in order: every character and object tagged on its shots and every location
    tagged on its scenes, then (with ``keyframes``) the frames of its shots picked as key frames and not stale.
    Also returns the tags whose asset has no image yet (they cannot be sent)."""
    tagged: Dict[str, List[str]] = {folder: [] for folder in REFERENCE_TYPES.values()}
    for scene, shots in parts:
        tagged["locations"] += scene["locations"]
        for shot in shots:
            tagged["characters"] += shot["characters"]
            tagged["objects"] += shot["objects"]
    references, without_image = [], []
    for asset_type, folder in REFERENCE_TYPES.items():
        for ref in dict.fromkeys(tagged[folder]):
            path = images[asset_type].get(ref)
            if path is None:
                without_image.append(ref)
                continue
            references.append({"kind": asset_type, "ref": ref, "label": _reference_label(asset_type, ref, path),
                               "path": relative(path)})
    if keyframes:
        for scene, shots in parts:
            for shot in shots:
                if shot["final_path"] and not shot["final_stale"] and shot["keyframe"]:
                    references.append({
                        "kind": "keyframe", "ref": shot["id"], "path": shot["final_path"],
                        "label": f"key frame of shot {scene['number']}.{shot['number']}: {_excerpt(shot['action'])}"})
    return references, without_image


def _unit_check(stored: Optional[Dict], current_hash: str) -> Optional[Dict]:
    """A stored check, when it was made of the current text."""
    return stored if stored and stored.get("hash") == current_hash else None


def _view(world: str, piece: str, text: str, meta: Dict) -> Dict:
    """The piece as the pages use it: parsed, with ids, tags, clips, files and what is stale or missing."""
    parsed = fountain.parse(text)
    world_data = read_world(world)
    known = {key: {asset["name"] for asset in world_data[folder]} for key, folder in TAG_FOLDERS.items()}
    images = {asset_type: reference_paths(world, asset_type) for asset_type in REFERENCE_TYPES}
    problems: List[Dict[str, Any]] = []
    #: Tags naming an asset the world does not have (deleted, or written by hand): fixed on the Storyboard.
    unknown_tags: List[Dict[str, Any]] = []
    seen: set = set()

    def unique(note: Dict) -> Optional[str]:
        found = note.get("id") if note.get("id") not in seen else None
        seen.add(found)
        return found

    scenes = []
    for scene_number, raw_scene in enumerate(parsed["scenes"], start=1):
        note = raw_scene["note"]
        scene = {
            "id": unique(note),
            "number": scene_number,
            "heading": raw_scene["heading"],
            "summary": raw_scene["summary"],
            "locations": list(note.get("loc", [])),
            "tagged": "loc" in note,
            "line": raw_scene["line"],
            "shots": [],
        }
        for name in scene["locations"]:
            if name.split(":")[0] not in known["loc"]:
                unknown_tags.append({"scope": "scene", "id": scene["id"], "label": f"scene {scene_number}",
                                     "field": "locations", "name": name})
        for shot_number, raw_shot in enumerate(raw_scene["shots"], start=1):
            shot_note = raw_shot["note"]
            shot_id = unique(shot_note)
            files = meta["shots"].get(shot_id, {}) if shot_id else {}
            shot = {
                "id": shot_id,
                "number": shot_number,
                "action": raw_shot["action"],
                "dialogue": raw_shot["dialogue"],
                "characters": list(shot_note.get("chars", [])),
                "objects": list(shot_note.get("objs", [])),
                "tagged": "chars" in shot_note or "objs" in shot_note,
                "tags_manual": bool(files.get("tags_manual")),
                "keyframe": files.get("keyframe", True) is not False,
                "line": raw_shot["start"],
                "final": files.get("final"),
                "final_path": _file(world, piece, files.get("final")),
            }
            check = files.get("check") or {}
            shot["missing"] = check.get("missing") if check.get("hash") == _shot_text_hash(raw_shot) else None
            # A frame is stale when its shot changed, or when it was rendered at another aspect ratio.
            shot["final_stale"] = bool(shot["final_path"]) and (
                files.get("final_hash") != fingerprint(scene, shot)
                or files.get("final_ratio", meta["aspect_ratio"]) != meta["aspect_ratio"]
            )
            for key, field in (("chars", "characters"), ("objs", "objects")):
                for name in shot[field]:
                    if name.split(":")[0] not in known[key]:
                        unknown_tags.append({"scope": "shot", "id": shot_id, "field": field, "name": name,
                                             "label": f"shot {scene_number}.{shot_number}"})
            for line in raw_shot["dialogue"]:
                if line["character"] not in known["chars"]:
                    problems.append({"line": raw_shot["end"], "message": f"{line['cue']} speaks but is not a "
                                     "character in this world."})
            scene["shots"].append(shot)
        scene_parts = [(scene, scene["shots"])]
        scene["text"] = unit_text(scene_parts)
        scene["text_hash"] = _hash(["still", scene["text"]])
        scene["check"] = _unit_check((meta["scenes"].get(scene["id"]) or {}).get("check"), scene["text_hash"])
        scenes.append(scene)

    sections = [{"id": unique(section["note"]), "title": section["title"], "level": section["level"],
                 "line": section["line"]} for section in parsed["sections"]]
    clips = _clips(world, piece, parsed, sections, scenes, meta, images)
    needs_ids = (sum(1 for scene in scenes if not scene["id"])
                 + sum(1 for scene in scenes for shot in scene["shots"] if not shot["id"])
                 + sum(1 for section in sections if not section["id"]))
    in_script = {shot["id"] for scene in scenes for shot in scene["shots"]}
    unlinked = [
        {"id": shot_id, "final_path": _file(world, piece, files.get("final"))}
        for shot_id, files in meta["shots"].items() if shot_id not in in_script and files.get("final")
    ]
    return {
        "name": piece,
        "type": meta["type"],
        "title": parsed["title"] or piece,
        "synopsis": parsed["synopsis"],
        "aspect_ratio": meta["aspect_ratio"],
        "final_provider": meta["final_provider"],
        "text": fountain.strip_notes(text),
        "scenes": scenes,
        "clips": clips,
        "lint": parsed["lint"],
        "problems": _dedupe(problems),
        "unknown_tags": unknown_tags,
        "needs_ids": needs_ids,
        "unlinked": [entry for entry in unlinked if entry["final_path"]],
    }


def _clips(world: str, piece: str, parsed: Dict, sections: List[Dict], scenes: List[Dict], meta: Dict,
           images: Dict[str, Dict[str, Path]]) -> List[Dict]:
    """The clips of a video piece (a still piece has none), each with its scenes and shots, text, length,
    references, check, video and next steps."""
    if meta["type"] != "video":
        return []
    owners = shot_owners(parsed)
    flat = [(scene, shot) for scene in scenes for shot in scene["shots"]]
    order: List[Optional[int]] = list(dict.fromkeys(owners)) if flat else []
    level = clip_level(parsed)
    if level is not None:  # an empty clip section still shows, so a new clip can be filled in
        order = [index for index, section in enumerate(sections) if section["level"] == level]
    if not order:
        order = [None]
    title = parsed["title"]
    clips = []
    for number, owner in enumerate(order, start=1):
        section = sections[owner] if owner is not None else None
        clip_id = section["id"] if section else WHOLE_PIECE
        parts: List[Tuple[Dict, List[Dict]]] = []
        for (scene, shot), shot_owner in zip(flat, owners):
            if shot_owner != owner:
                continue
            if parts and parts[-1][0] is scene:
                parts[-1][1].append(shot)
            else:
                parts.append((scene, [shot]))
        entry = meta["clips"].get(clip_id, {}) if clip_id else {}
        duration = entry.get("duration") if entry.get("duration") in DURATIONS else DEFAULT_DURATION
        clip_title = section["title"] if section else title
        text = unit_text(parts, title=clip_title)
        references, without_image = _references(parts, images, keyframes=True)
        prompt_text = unit_text(parts, dialogue=False)
        text_hash = _hash(["video", text, list(tagging.CLIP_CHECKS)])
        video_hash = _hash([prompt_text, duration, [(ref["label"], ref["path"]) for ref in references]])
        video_path = _file(world, piece, entry.get("video"))
        check = _unit_check(entry.get("check"), text_hash)
        words = sum(len(said["text"].split()) for _, shots in parts for shot in shots for said in shot["dialogue"])
        shot_count = sum(len(shots) for _, shots in parts)
        clip = {
            "id": clip_id,
            "number": number,
            "title": clip_title,
            "line": section["line"] if section else None,
            "scenes": [scene["id"] for scene, _ in parts],
            "shots": [shot["id"] for _, shots in parts for shot in shots],
            "parts": [{"scene": scene["id"], "shots": [shot["id"] for shot in shots]} for scene, shots in parts],
            "shot_count": shot_count,
            "duration": duration,
            "text": text,
            "prompt_text": prompt_text,
            "text_hash": text_hash,
            "references": references,
            "without_image": without_image,
            "words": words,
            "spoken_seconds": round(words / WORDS_PER_SECOND, 1),
            "price": round(VIDEO_MODELS[DEFAULT_VIDEO_MODEL]["usd_per_second"] * duration, 2),
            "check": check,
            "video_path": video_path,
            "video_stale": bool(video_path) and entry.get("video_hash") != video_hash,
            "_video_hash": video_hash,
        }
        clip["next_steps"] = _next_steps(clip)
        clips.append(clip)
    return clips


def _next_steps(clip: Dict) -> List[str]:
    """What to do next for a clip, in order: what blocks its render first."""
    steps = []
    if not clip["shot_count"]:
        return ["Write the clip: a scene heading and its shots under this section."]
    if clip["without_image"]:
        steps.append("Generate an image for " + ", ".join(clip["without_image"]) + " (tagged, but with no image to "
                     "send).")
    if clip["check"] is None:
        steps.append("Check this clip: it tags its shots and lists what is missing before you pay for the render.")
    else:
        missing = (clip["check"].get("assets") or {}).get("missing_assets") or []
        if missing:
            steps.append("Create the missing assets (" + ", ".join(item["name"] for item in missing) + "), or write "
                         "them out of the clip.")
    if len(clip["references"]) > MAX_REFERENCES:
        steps.append(f"Cut the references to {MAX_REFERENCES} (it has {len(clip['references'])}): untick key frames "
                     "or remove tags.")
    if clip["spoken_seconds"] > clip["duration"]:
        steps.append(f"Lengthen the clip to about {int(clip['spoken_seconds']) + 1} s: its lines take about "
                     f"{clip['spoken_seconds']} s to say.")
    if not clip["video_path"]:
        steps.append("Generate the clip.")
    elif clip["video_stale"]:
        steps.append("Regenerate the clip: its text, length or references changed after it was made.")
    return steps or ["Done: the clip is up to date."]


def _dedupe(problems: List[Dict]) -> List[Dict]:
    seen, result = set(), []
    for problem in problems:
        key = (problem["line"], problem["message"])
        if key not in seen:
            seen.add(key)
            result.append(problem)
    return result


def _public(view: Dict) -> Dict:
    """The view without its private fields."""
    for clip in view["clips"]:
        clip.pop("_video_hash", None)
    return view


def read_piece(world: str, piece: str) -> Dict:
    text, meta = _read(world, piece)
    return _public(_view(world, piece, text, meta))


def list_summaries(world: str) -> List[Dict]:
    summaries = []
    for name in list_pieces(world):
        view = read_piece(world, name)
        summaries.append({
            "name": name, "title": view["title"], "synopsis": view["synopsis"], "type": view["type"],
            "scene_count": len(view["scenes"]), "shot_count": sum(len(scene["shots"]) for scene in view["scenes"]),
            "clip_count": len(view["clips"]),
        })
    return summaries


def find_shot(view: Dict, shot_id: str) -> Tuple[Dict, Dict]:
    """The scene a shot is in, and the shot."""
    for scene in view["scenes"]:
        for shot in scene["shots"]:
            if shot["id"] == shot_id:
                return scene, shot
    raise ValueError(f"no shot {shot_id!r} in this piece - save or reprocess the script first")


def find_clip(view: Dict, clip_id: str) -> Dict:
    for clip in view["clips"]:
        if clip["id"] == clip_id:
            return clip
    raise ValueError(f"no clip {clip_id!r} in this piece - save or reprocess the script first")


def find_scene(view: Dict, scene_id: str) -> Dict:
    for scene in view["scenes"]:
        if scene["id"] == scene_id:
            return scene
    raise ValueError(f"no scene {scene_id!r} in this piece - save or reprocess the script first")


# --- saving text -----------------------------------------------------------------

def preview(world: str, piece: str, text: str) -> Dict:
    """What saving ``text`` would change (nothing written, no AI), its lint and its preview elements."""
    current, meta = _read(world, piece)
    old, new = fountain.parse(current), fountain.parse(fountain.strip_notes(text))
    matched = sync.match(old, new)
    return {"summary": _describe(matched["summary"], old, meta), "lint": new["lint"], "elements": new["elements"]}


def _describe(summary: Dict, old: Dict, meta: Dict) -> Dict:
    """The summary, plus how many frames would go stale or be unlinked."""
    def files(pairs: List) -> Dict[str, int]:
        ids = [old["scenes"][s]["shots"][n]["note"].get("id") for s, n in pairs]
        return {"frames": sum(1 for shot_id in ids if meta["shots"].get(shot_id, {}).get("final"))}
    return {**{key: summary[key] for key in ("scenes", "shots", "changed")},
            "stale": files(summary["modified_shots"]), "unlinked": files(summary["removed_shots"])}


def _section_notes(old: Dict, new: Dict, matched: Dict, taken: set, used: set) -> List[Dict]:
    """An id for each section of ``new``: the saved section most of its shots came from (at the same level), else a
    saved one with the same title, else a new one. So a renamed or rewritten clip keeps its video."""
    old_owners, new_owners = shot_owners(old), shot_owners(new)
    old_index = {}  # (old scene, old shot) -> old section index
    flat = 0
    for number, scene in enumerate(old["scenes"]):
        for shot_number, _ in enumerate(scene["shots"]):
            old_index[(number, shot_number)] = old_owners[flat]
            flat += 1
    votes: Dict[int, Dict[int, int]] = {}
    flat = 0
    for number, scene in enumerate(new["scenes"]):
        for shot_number, _ in enumerate(scene["shots"]):
            pair = matched["shots"][number][shot_number]
            if pair is not None and new_owners[flat] is not None and old_index.get(tuple(pair)) is not None:
                tally = votes.setdefault(new_owners[flat], {})
                tally[old_index[tuple(pair)]] = tally.get(old_index[tuple(pair)], 0) + 1
            flat += 1
    claimed: set = set()
    notes = []
    for index, section in enumerate(new["sections"]):
        candidates = [(count, old_number) for old_number, count in votes.get(index, {}).items()
                      if old["sections"][old_number]["level"] == section["level"] and old_number not in claimed]
        chosen = max(candidates)[1] if candidates else next(
            (number for number, old_section in enumerate(old["sections"])
             if old_section["title"] == section["title"] and number not in claimed), None)
        note = dict(old["sections"][chosen]["note"]) if chosen is not None else {}
        if chosen is not None:
            claimed.add(chosen)
        if not note.get("id") or note["id"] in used:
            note["id"] = _new_id(taken)
        used.add(note["id"])
        notes.append(note)
    return notes


def save_text(world: str, piece: str, text: str) -> Dict:
    """Save the editor's ``text``: ids carried over from the saved script, the previous file kept in
    ``.versions/``. No model is called: tags and checks come with Check. Returns the piece and the summary."""
    with _lock:
        current, meta = _read(world, piece)
        old = fountain.parse(current)
        clean = fountain.strip_notes(text)
        new = fountain.parse(clean)
        matched = sync.match(old, new)
        summary = _describe(matched["summary"], old, meta)
        taken = _all_ids(old, meta)
        used: set = set()
        scene_notes, shot_notes = [], []
        for number, scene in enumerate(new["scenes"]):
            before = matched["scenes"][number]
            note = dict(old["scenes"][before]["note"]) if before is not None else {}
            if not note.get("id") or note["id"] in used:
                note["id"] = _new_id(taken)
            used.add(note["id"])
            scene_notes.append(note)
            notes = []
            for shot_number, _ in enumerate(scene["shots"]):
                pair = matched["shots"][number][shot_number]
                shot_note = dict(old["scenes"][pair[0]]["shots"][pair[1]]["note"]) if pair else {}
                if not shot_note.get("id") or shot_note["id"] in used:
                    shot_note["id"] = _new_id(taken)
                used.add(shot_note["id"])
                notes.append(shot_note)
            shot_notes.append(notes)
        section_notes = _section_notes(old, new, matched, taken, used)
        _write_text(world, piece, fountain.annotate(clean, scene_notes, shot_notes, section_notes))
        return {"piece": read_piece(world, piece), "summary": summary}


def _all_ids(parsed: Dict, meta: Dict) -> set:
    """Every id in use, so a new one never takes the id (and files) of something that left the script."""
    ids = set(meta["shots"]) | set(meta["scenes"]) | set(meta["clips"]) | {WHOLE_PIECE}
    ids |= {section["note"].get("id") for section in parsed["sections"]}
    for scene in parsed["scenes"]:
        ids.add(scene["note"].get("id"))
        ids |= {shot["note"].get("id") for shot in scene["shots"]}
    return {i for i in ids if i}


def reprocess_preview(world: str, piece: str) -> Dict:
    """What :func:`reprocess` would do, without doing it."""
    view = read_piece(world, piece)
    return {"ids": view["needs_ids"], "unlinked": len(view["unlinked"])}


def reprocess(world: str, piece: str) -> Dict:
    """Read the file as it is on disk (it may have been edited elsewhere) and give every section, scene and shot
    without one an id. Nothing already there changes, and no model is called."""
    with _lock:
        text, meta = _read(world, piece)
        parsed = fountain.parse(text)
        taken = _all_ids(parsed, meta)
        used: set = set()

        def with_id(note: Dict) -> Dict:
            note = dict(note)
            if not note.get("id") or note["id"] in used:
                note["id"] = _new_id(taken)
            used.add(note["id"])
            return note
        section_notes = [with_id(section["note"]) for section in parsed["sections"]]
        scene_notes, shot_notes = [], []
        for scene in parsed["scenes"]:
            scene_notes.append(with_id(scene["note"]))
            shot_notes.append([with_id(shot["note"]) for shot in scene["shots"]])
        _write_text(world, piece, fountain.annotate(text, scene_notes, shot_notes, section_notes))
        return {"piece": read_piece(world, piece)}


# --- notes and settings from the pages ---------------------------------------------

def _notes(parsed: Dict) -> Tuple[List[Dict], List[Dict], List[List[Dict]]]:
    return ([dict(section["note"]) for section in parsed["sections"]],
            [dict(scene["note"]) for scene in parsed["scenes"]],
            [[dict(shot["note"]) for shot in scene["shots"]] for scene in parsed["scenes"]])


def _edit_notes(world: str, piece: str, change: Callable[[List[Dict], List[List[Dict]]], None]) -> None:
    """Change the scene and shot notes in the file, and nothing else in it. No version is kept: the words do not
    change."""
    text, _ = _read(world, piece)
    section_notes, scene_notes, shot_notes = _notes(fountain.parse(text))
    change(scene_notes, shot_notes)
    _write_text(world, piece, fountain.annotate(text, scene_notes, shot_notes, section_notes), keep_version=False)


def set_shot(world: str, piece: str, shot_id: str, *, characters: Optional[List[str]] = None,
             objects: Optional[List[str]] = None, keyframe: Optional[bool] = None) -> Dict:
    """Change a shot's tags (by hand: Check will not add to them again) or whether its frame is sent as a key
    frame with its clip."""
    with _lock:
        find_shot(read_piece(world, piece), shot_id)
        if characters is not None or objects is not None:
            def change(_: List[Dict], shot_notes: List[List[Dict]]) -> None:
                for note in (note for notes in shot_notes for note in notes if note.get("id") == shot_id):
                    if characters is not None:
                        note["chars"] = characters
                        note.setdefault("objs", [])
                    if objects is not None:
                        note["objs"] = objects
                        note.setdefault("chars", [])
            _edit_notes(world, piece, change)
        _, meta = _read(world, piece)
        entry = meta["shots"].setdefault(shot_id, {})
        if keyframe is not None:
            entry["keyframe"] = keyframe
        if characters is not None or objects is not None:
            entry["tags_manual"] = True
        _write_meta(world, piece, meta)
        return read_piece(world, piece)


def set_scene(world: str, piece: str, scene_id: str, locations: List[str]) -> Dict:
    """Set a scene's locations by hand (Check will not change them again)."""
    with _lock:
        find_scene(read_piece(world, piece), scene_id)

        def change(scene_notes: List[Dict], _: List[List[Dict]]) -> None:
            for note in scene_notes:
                if note.get("id") == scene_id:
                    note["loc"] = locations
        _edit_notes(world, piece, change)
        _, meta = _read(world, piece)
        meta["scenes"].setdefault(scene_id, {})["tags_manual"] = True
        _write_meta(world, piece, meta)
        return read_piece(world, piece)


def set_clip(world: str, piece: str, clip_id: str, duration: int) -> Dict:
    """Set a clip's length in seconds."""
    if duration not in DURATIONS:
        raise ValueError(f"a clip is {DURATIONS[0]} to {DURATIONS[-1]} seconds long")
    with _lock:
        find_clip(read_piece(world, piece), clip_id)
        _, meta = _read(world, piece)
        meta["clips"].setdefault(clip_id, {})["duration"] = duration
        _write_meta(world, piece, meta)
        return read_piece(world, piece)


def set_settings(world: str, piece: str, aspect_ratio: Optional[str] = None,
                 final_provider: Optional[str] = None, piece_type: Optional[str] = None) -> Dict:
    with _lock:
        _, meta = _read(world, piece)
        if aspect_ratio is not None:
            if aspect_ratio not in ASPECT_RATIOS:
                raise ValueError(f"aspect_ratio must be one of {list(ASPECT_RATIOS)}")
            meta["aspect_ratio"] = aspect_ratio
        if final_provider is not None:
            if final_provider not in FINAL_PROVIDERS:
                raise ValueError(f"final_provider must be one of {list(FINAL_PROVIDERS)}")
            meta["final_provider"] = final_provider
        if piece_type is not None:
            if piece_type not in PIECE_TYPES:
                raise ValueError(f"a piece's type must be one of {list(PIECE_TYPES)}")
            meta["type"] = piece_type
        _write_meta(world, piece, meta)
        return read_piece(world, piece)


def set_shot_final(world: str, piece: str, shot_id: str, path: Path, final_provider: Optional[str] = None) -> Dict:
    """Point a shot's frame at a new file in its piece, with the fingerprint it was made from. The previous file
    stays on disk."""
    with _lock:
        text, meta = _read(world, piece)
        scene, shot = find_shot(_view(world, piece, text, meta), shot_id)
        entry = meta["shots"].setdefault(shot_id, {})
        entry["final"] = path.relative_to(piece_dir(world, piece)).as_posix()
        entry["final_hash"] = fingerprint(scene, shot)
        entry["final_ratio"] = meta["aspect_ratio"]
        if final_provider:
            meta["final_provider"] = final_provider
        _write_meta(world, piece, meta)
        return read_piece(world, piece)


def clip_for_render(world: str, piece: str, clip_id: str) -> Dict:
    """A clip with its private video fingerprint, for rendering."""
    text, meta = _read(world, piece)
    return find_clip(_view(world, piece, text, meta), clip_id)


def set_clip_video(world: str, piece: str, clip_id: str, path: Path, video_hash: str) -> Dict:
    """Point a clip at its new video, with the fingerprint it was made from. The previous file stays on disk."""
    with _lock:
        _, meta = _read(world, piece)
        entry = meta["clips"].setdefault(clip_id, {})
        entry["video"] = path.relative_to(piece_dir(world, piece)).as_posix()
        entry["video_hash"] = video_hash
        entry.setdefault("duration", DEFAULT_DURATION)
        _write_meta(world, piece, meta)
        return read_piece(world, piece)


# --- check: Jev and Gemini, right before generating ------------------------------------

def check(world: str, piece: str, unit: str, unit_id: str) -> Dict:
    """Check one clip (``unit`` ``"clip"``) or scene (``"scene"``) before generating it: Jev adds the tags it finds
    (never to tags set by hand) and asks its readiness questions, and Gemini lists the assets the world is missing
    and what to build elsewhere, both at once. Returns the piece and any warning (a part that failed)."""
    with _lock:
        text, meta = _read(world, piece)
        view = _view(world, piece, text, meta)
    if unit == "clip":
        found = find_clip(view, unit_id)
        by_id = {scene["id"]: scene for scene in view["scenes"]}
        shots_by_id = {shot["id"]: shot for scene in view["scenes"] for shot in scene["shots"]}
        parts = [(by_id[part["scene"]], [shots_by_id[shot] for shot in part["shots"]]) for part in found["parts"]]
        mode, unit_hash = "video", found["text_hash"]
    elif unit == "scene":
        scene = find_scene(view, unit_id)
        parts, mode, unit_hash = [(scene, scene["shots"])], "still", scene["text_hash"]
    else:
        raise ValueError("unit must be clip or scene")
    if not any(shots for _, shots in parts):
        raise ValueError("there is nothing to check yet: write its shots first")
    world_data = read_world(world)
    request = [{
        "key": scene["id"], "heading": scene["heading"], "summary": scene["summary"],
        "tag": not scene["locations"] and not (meta["scenes"].get(scene["id"]) or {}).get("tags_manual"),
        "shots": [{"key": shot["id"], "action": shot["action"], "characters": shot["characters"],
                   "dialogue": " / ".join(f"{line['cue']}: {line['text']}" for line in shot["dialogue"]),
                   "tag": not shot["tags_manual"]} for shot in shots],
    } for scene, shots in parts]
    words = unit_text(parts)
    with ThreadPoolExecutor(max_workers=2) as pool:
        jev = pool.submit(tagging.check, world_data, request, unit_text(parts, dialogue=False), mode)
        llm = pool.submit(gemini.asset_list, world_data, words, "video" if mode == "video" else "image")
        warnings, tags, assets = [], None, None
        try:
            tags = jev.result()
        except Exception as exc:  # one failing part must not lose the other
            warnings.append(f"Jev (tags and readiness) failed: {exc}")
        try:
            assets = llm.result()
        except Exception as exc:
            warnings.append(f"Gemini (asset list) failed: {exc}")
    if tags is None and assets is None:
        raise RuntimeError("; ".join(warnings))
    with _lock:
        if tags is not None:
            def change(scene_notes: List[Dict], shot_notes: List[List[Dict]]) -> None:
                # The model only adds: a scene that has a location keeps it; a shot keeps every tag it has.
                for note in scene_notes:
                    found_locations = tags["scenes"].get(note.get("id"))
                    if found_locations and not note.get("loc"):
                        note["loc"] = found_locations
                for note in (note for notes in shot_notes for note in notes):
                    result = tags["shots"].get(note.get("id"))
                    if result is None or "chars" not in result:
                        continue
                    for key in ("chars", "objs"):
                        current = list(note.get(key, []))
                        bases = {name.split(":")[0] for name in current}
                        note[key] = current + [name for name in result[key] if name.split(":")[0] not in bases]
            _edit_notes(world, piece, change)
        text, meta = _read(world, piece)
        parsed = fountain.parse(text)
        if tags is not None and mode == "still":
            for raw_scene in parsed["scenes"]:
                for raw_shot in raw_scene["shots"]:
                    result = tags["shots"].get(raw_shot["note"].get("id"))
                    if result and "missing" in result:
                        meta["shots"].setdefault(raw_shot["note"]["id"], {})["check"] = {
                            "hash": _shot_text_hash(raw_shot), "missing": result["missing"]}
        stored = {"hash": unit_hash, "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                  "missing": tags["missing"] if tags is not None and mode == "video" else None,
                  "assets": assets, "warnings": warnings}
        meta["clips" if unit == "clip" else "scenes"].setdefault(unit_id, {})["check"] = stored
        _write_meta(world, piece, meta)
        return {"piece": read_piece(world, piece), "warning": "; ".join(warnings) or None}


# --- versions ----------------------------------------------------------------------

def list_versions(world: str, piece: str) -> List[Dict]:
    """Every kept version, newest first: ``name`` and when (UTC)."""
    directory = piece_dir(world, piece) / VERSIONS_DIR
    if not directory.is_dir():
        return []
    versions = []
    for path in sorted(directory.glob("*.fountain"), reverse=True):
        stamp = datetime.strptime(path.stem, "%Y%m%d-%H%M%S-%f").replace(tzinfo=timezone.utc)
        versions.append({"name": path.stem, "saved_at": stamp.isoformat(timespec="seconds")})
    return versions


def read_version(world: str, piece: str, version: str) -> str:
    path = piece_dir(world, piece) / VERSIONS_DIR / f"{Path(version).name}.fountain"
    if not path.is_file():
        raise ValueError(f"no version {version!r}")
    return fountain.strip_notes(path.read_text())


def restore_version(world: str, piece: str, version: str) -> Dict:
    """Make an older version the script again. The current one is kept as a version first, so this can be undone."""
    with _lock:
        path = piece_dir(world, piece) / VERSIONS_DIR / f"{Path(version).name}.fountain"
        if not path.is_file():
            raise ValueError(f"no version {version!r}")
        _write_text(world, piece, path.read_text())
        return read_piece(world, piece)


# --- pieces ---------------------------------------------------------------------

def _title_page(title: str, synopsis: str) -> str:
    lines = [f"Title: {' '.join(title.split())}"]
    if synopsis.strip():
        lines.append("Synopsis:")
        lines += [f"    {line.strip()}" for line in synopsis.strip().splitlines() if line.strip()]
    return "\n".join(lines) + "\n\n"


def create_piece(world: str, title: str, synopsis: str = "", aspect_ratio: str = "landscape",
                 piece_type: str = "video") -> str:
    """A new piece named after its title, starting from its type's template."""
    if piece_type not in PIECE_TYPES:
        raise ValueError(f"a piece's type must be one of {list(PIECE_TYPES)}")
    directory = new_child_dir(pieces_dir(world), title, "piece")
    directory.mkdir(parents=True)
    (directory / SCRIPT_FILE).write_text(_with_ids(_title_page(title, synopsis) + TEMPLATES[piece_type]))
    _write_meta(world, directory.name, {"type": piece_type, "aspect_ratio": aspect_ratio,
                                        "created": datetime.now(timezone.utc).isoformat()})
    return directory.name


def _with_ids(text: str) -> str:
    """``text`` with an id on every section, scene and shot (and no tags)."""
    parsed = fountain.parse(text)
    taken: set = set()
    return fountain.annotate(text, [{"id": _new_id(taken)} for _ in parsed["scenes"]],
                             [[{"id": _new_id(taken)} for _ in scene["shots"]] for scene in parsed["scenes"]],
                             [{"id": _new_id(taken)} for _ in parsed["sections"]])


def delete_piece(world: str, piece: str) -> None:
    """Hide a piece with all its files: its folder moves into ``pieces/.deleted/``."""
    move_to_deleted(existing_dir(piece_dir(world, piece), "piece"))


def _rename_cues(text: str, old: str, new: str) -> str:
    """Rename every dialogue cue naming character ``old`` to ``new`` (``OLD CRAB (V.O.)`` -> ``CRAB BOSS (V.O.)``)."""
    lines = text.split("\n")
    spoken = new.replace("_", " ").upper()
    for index, line in enumerate(lines):
        before = lines[index - 1] if index else ""
        after = lines[index + 1] if index + 1 < len(lines) else ""
        if (not before.strip() and after.strip() and fountain._is_cue(line.strip())
                and fountain.cue_name(line.strip()) == old):
            name = fountain._name_part(line.lstrip("@")).strip()
            lines[index] = line.replace(name, spoken, 1)
    return "\n".join(lines)


def _rewrite_tags(world: str, folder: str, change: Callable[[str], Optional[str]],
                  cues: Optional[tuple] = None) -> None:
    """Apply ``change`` to every tag in one world ``folder`` in every piece (``None`` drops the tag), and rename
    the dialogue cues ``cues = (old, new)``. A frame, clip or check that was current before stays current: the
    asset is the same one, only its name or its tags changed."""
    key = next(key for key, name in TAG_FOLDERS.items() if name == folder)
    for piece in list_pieces(world):
        with _lock:
            text, meta = _read(world, piece)
            before = _view(world, piece, text, meta)
            frames_ok = {shot["id"] for scene in before["scenes"] for shot in scene["shots"]
                         if shot["id"] and shot["final_path"] and not shot["final_stale"]}
            clips_ok = {clip["id"] for clip in before["clips"] if clip["video_path"] and not clip["video_stale"]}
            checked = {("clip", clip["id"]) for clip in before["clips"] if clip["check"]}
            checked |= {("scene", scene["id"]) for scene in before["scenes"] if scene["check"]}
            shot_checked = {shot["id"] for scene in before["scenes"] for shot in scene["shots"]
                            if shot["missing"] is not None}
            section_notes, scene_notes, shot_notes = _notes(fountain.parse(text))
            for note in scene_notes + [note for notes in shot_notes for note in notes]:
                if key in note:
                    note[key] = list(dict.fromkeys(new for ref in note[key] if (new := change(ref))))
            clean = fountain.strip_notes(text)
            renamed = _rename_cues(clean, *cues) if cues else clean
            new_text = fountain.annotate(renamed, scene_notes, shot_notes, section_notes)
            if new_text == text:
                continue
            _write_text(world, piece, new_text, keep_version=renamed != clean)
            after = _view(world, piece, new_text, meta)
            for scene in after["scenes"]:
                for shot in scene["shots"]:
                    if shot["id"] in frames_ok:
                        meta["shots"][shot["id"]]["final_hash"] = fingerprint(scene, shot)
                    if shot["id"] in shot_checked:
                        meta["shots"][shot["id"]]["check"]["hash"] = _hash(
                            [fountain.shot_text(shot), list(tagging.FRAME_CHECKS)])
                if ("scene", scene["id"]) in checked:
                    meta["scenes"][scene["id"]]["check"]["hash"] = scene["text_hash"]
            # Key frames count as references only once current, so the clips are read with the frames updated.
            for clip in _view(world, piece, new_text, meta)["clips"]:
                if clip["id"] in clips_ok:
                    meta["clips"][clip["id"]]["video_hash"] = clip["_video_hash"]
                if ("clip", clip["id"]) in checked:
                    meta["clips"][clip["id"]]["check"]["hash"] = clip["text_hash"]
            _write_meta(world, piece, meta)


def rename_references(world: str, folder: str, old: str, new: str) -> None:
    """Point every tag naming asset ``old`` (``old`` and ``old:variation``) in one ``folder`` at ``new``, and rename a
    character's dialogue cues with it."""
    _rewrite_tags(world, folder, lambda ref: new + ref[len(old):] if ref == old or ref.startswith(f"{old}:") else ref,
                  cues=(old, new) if folder == "characters" else None)


def remove_references(world: str, folder: str, name: str, variation: Optional[str] = None) -> None:
    """Drop the tags naming a deleted asset. A deleted variation's tags fall back to the asset's preferred image."""
    if variation:
        _rewrite_tags(world, folder, lambda ref: name if ref == f"{name}:{variation}" else ref)
    else:
        _rewrite_tags(world, folder, lambda ref: None if ref == name or ref.startswith(f"{name}:") else ref)


def usage(world: str) -> Dict[str, Dict[str, Dict[str, Any]]]:
    """Where each asset and variation is tagged: folder -> reference -> ``{"count", "pieces"}``. A bare name counts
    every tag of the asset (any variation); ``name:variation`` only the tags naming that variation. Characters and
    objects are counted in shots, locations in scenes."""
    found: Dict[str, Dict[str, Dict[str, Any]]] = {folder: {} for folder in TAG_FOLDERS.values()}

    def add(folder: str, ref: str, title: str) -> None:
        for key in {ref.split(":")[0], ref}:
            entry = found[folder].setdefault(key, {"count": 0, "pieces": []})
            entry["count"] += 1
            if title not in entry["pieces"]:
                entry["pieces"].append(title)

    for piece in list_pieces(world):
        view = read_piece(world, piece)
        for scene in view["scenes"]:
            for ref in scene["locations"]:
                add("locations", ref, view["title"])
            for shot in scene["shots"]:
                for folder in ("characters", "objects"):
                    for ref in shot[folder]:
                        add(folder, ref, view["title"])
    return found


# --- prompts ---------------------------------------------------------------------

def references(scene: Dict, shot: Dict) -> Dict[str, List[str]]:
    """World folder -> the shot's references in it: its characters and objects, and its scene's locations."""
    return {"characters": shot["characters"], "locations": scene["locations"], "objects": shot["objects"]}


#: What a frame is for, by piece type: a still piece's frame is the picture; a video piece's guides its clip.
FRAME_PURPOSE = {
    "still": "Draw this shot as one finished picture.",
    "video": "Draw the one moment that shows this shot best: it is a key frame that guides a video.",
}


def frame_description(scene: Dict, shot: Dict, cast: List[str], piece_type: str = "still") -> str:
    """What a shot's frame should show: the scene's heading, the shot's action and ``cast``. The scene's summary is
    left out: it tells the whole scene, which pulls the image away from this shot."""
    lines = [scene["heading"], shot["action"], FRAME_PURPOSE[piece_type]]
    if cast:
        lines.append("In this shot:\n" + "\n".join(f"- {line}" for line in cast))
    return "\n".join(line for line in lines if line.strip())


# --- episodes from before Fountain ---------------------------------------------------

def _migrate(directory: Path) -> None:
    """Write ``script.fountain`` and ``piece.json`` for an episode that has only a ``script.json`` (or nothing).

    Every scene and shot keeps its words, its references (a scene's characters and
    objects go to each of its shots) and its frame and video. A shot's type and
    camera move become words in its action. The ``script.json`` stays.
    """
    legacy = directory / LEGACY_SCRIPT_FILE
    raw = json.loads(legacy.read_text()) if legacy.is_file() else {}
    folders = [name for name in subfolders(directory) if name not in (SHOTS_DIR, CLIPS_DIR)]
    by_id = {scene.get("id"): scene for scene in raw.get("scenes", []) if scene.get("id") in folders}
    order = list(by_id) + sorted(set(folders) - set(by_id), key=_natural)

    body: List[str] = []
    taken: set = set()
    plan = []  # per scene: (scene note, [(shot note, files)])
    for number, scene_id in enumerate(order, start=1):
        scene = by_id.get(scene_id, {})
        heading = str(scene.get("heading", "")).strip() or f"SCENE {number}"
        body += [fountain.force_heading(heading), ""]
        body += [f"= {line.strip()}" for line in str(scene.get("summary", "")).splitlines() if line.strip()]
        if body[-1] != "":
            body.append("")
        scene_note = {"id": _new_id(taken), "loc": [str(ref) for ref in scene.get("locations", [])]}
        shots = []
        for shot in scene.get("shots", []):
            words = []
            if shot.get("type"):
                words.append(f"{shot['type']}.")
            words.append(str(shot.get("action", "")).strip())
            if shot.get("camera") and shot.get("camera") != "Static":
                words.append(f"Camera: {str(shot['camera']).lower()}.")
            body += [fountain.force_action(" ".join(word for word in words if word)), ""]
            shot_note = {
                "id": _new_id(taken),
                "chars": [str(ref) for ref in scene.get("characters", [])],
                "objs": [str(ref) for ref in scene.get("objects", [])],
            }
            files = {}
            for field in ("final", "video"):
                name = shot.get(field)
                if name and (directory / scene_id / Path(str(name)).name).is_file():
                    files[field] = f"{scene_id}/{Path(str(name)).name}"
            shots.append((shot_note, files))
        plan.append((scene_note, shots))

    text = _title_page(str(raw.get("title") or directory.name), str(raw.get("synopsis", ""))) + "\n".join(body)
    text = fountain.annotate(text, [note for note, _ in plan], [[note for note, _ in shots] for _, shots in plan])
    meta = {"aspect_ratio": raw.get("aspect_ratio"), "final_provider": raw.get("final_provider"),
            "shots": {}, "scenes": {}}
    # Frames stay current: they were made from what was just converted.
    parsed = fountain.parse(text)
    for raw_scene, (_, shots) in zip(parsed["scenes"], plan):
        scene = {"heading": raw_scene["heading"], "summary": raw_scene["summary"],
                 "locations": raw_scene["note"].get("loc", [])}
        for raw_shot, (note, files) in zip(raw_scene["shots"], shots):
            shot = {"action": raw_shot["action"], "characters": note["chars"], "objects": note["objs"]}
            if files.get("final"):
                files["final_hash"] = fingerprint(scene, shot)
            meta["shots"][note["id"]] = files
    (directory / SCRIPT_FILE).write_text(text)
    write_json(directory / PIECE_FILE, _clean_meta(meta))
