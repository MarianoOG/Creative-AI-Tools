"""Pieces: a script each, and what was rendered from it. A **video** piece is made of clips, a **still** one of frames.

    <world>/pieces/<piece>/script.fountain    the source of truth for every word, the order and the tags
    <world>/pieces/<piece>/piece.json         settings, and what was rendered and checked, by id
    <world>/pieces/<piece>/shots/, clips/     the frames and the videos
    <world>/pieces/<piece>/.versions/         the script before each save

``piece.json`` remembers a *hash* of what each frame, video and check was made from, so one made before its text,
tags or references changed is known to be out of date. What leaves the script stays in ``piece.json``: restoring an
older version finds its files again. The hashes are on disk in real worlds: change how one is made, and everything
made before reads as out of date.
"""

import hashlib
import json
import re
import secrets
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from PIL import Image

from app import checks
from app.files import LOCK, discard, find_folder, folders, new_folder, now, relative, write
from app.fountain import (
    carry_notes, clip_of, clip_sections, noted, parse, rename_cues, shot_text, speaker_names,
    strip_notes, write_notes,
)
from app.media import shown
from app.runware import DEFAULT_MODEL, MODELS, VIDEO
from app.worlds import KINDS, images, read_world, world_folder

#: The id of the one clip of a video piece without sections.
WHOLE_PIECE = "piece"
WORDS_PER_SECOND = 2.5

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


# --- files -------------------------------------------------------------------------------

def piece_folder(world: str, piece: str) -> Path:
    return find_folder(world_folder(world) / "pieces", piece, "piece")


def read_piece(world: str, piece: str) -> tuple[str, dict]:
    """The script with its notes, and ``piece.json``."""
    folder = piece_folder(world, piece)
    file = folder / "piece.json"
    meta = {"created": "", "type": "video", "aspect_ratio": "landscape", "final_provider": DEFAULT_MODEL,
            "shots": {}, "scenes": {}, "clips": {}} | (json.loads(file.read_text()) if file.is_file() else {})
    if meta["final_provider"] not in MODELS:
        meta["final_provider"] = DEFAULT_MODEL
    return (folder / "script.fountain").read_text(), meta


def _write_script(world: str, piece: str, text: str, keep_version: bool = True) -> None:
    file = piece_folder(world, piece) / "script.fountain"
    before = file.read_text()
    if before == text:
        return
    if keep_version:
        versions = file.parent / ".versions"
        versions.mkdir(exist_ok=True)
        write(versions / f"{datetime.now(timezone.utc):%Y%m%d-%H%M%S-%f}.fountain", before)
    write(file, text)


@contextmanager
def changing(world: str, piece: str):
    """The parsed script, whose notes can be changed, and ``piece.json``: read, handed over and saved."""
    with LOCK:
        text, meta = read_piece(world, piece)
        script = parse(text)
        yield script, meta
        _write_script(world, piece, write_notes(text, script), keep_version=False)
        write(piece_folder(world, piece) / "piece.json", meta)


def _hash(data) -> str:
    return hashlib.sha1(json.dumps(data).encode()).hexdigest()[:16]


# --- a piece as the pages and the assistant see it ---------------------------------------------

def _not_found(item_id: str) -> ValueError:
    return ValueError(f"nothing with the id {item_id!r} in this piece: save or reprocess the script first")


def find(items: list[dict], item_id: str) -> dict:
    for item in items:
        if item["id"] == item_id:
            return item
    raise _not_found(item_id)


def shots_of(view: dict) -> list[dict]:
    return [shot for scene in view["scenes"] for shot in scene["shots"]]


def view_piece(world: str, piece: str) -> dict:
    text, meta = read_piece(world, piece)
    return _view(world, piece, text, meta)


def _view(world: str, piece: str, text: str, meta: dict) -> dict:
    folder, script, pictures = piece_folder(world, piece), parse(text), images(world)
    known = {list_: {asset["name"] for asset in items} for list_, items in read_world(world).items() if list_ in
             KINDS.values()}
    unknown_tags, ids = [], []

    def identify(item: dict, entries: dict) -> dict:
        """Give ``item`` its id (``None`` when missing or used twice). Returns its note and its ``entries`` in
        ``piece.json``."""
        note = item.pop("note")
        item["id"] = note.get("id") if note.get("id") not in ids else None
        ids.append(item["id"])
        return note | entries.get(item["id"], {})

    def tags(item: dict, saved: dict, label: str, *lists: str) -> None:
        item["tags_manual"] = bool(saved.get("tags_manual"))
        for list_ in lists:
            item[list_] = saved.get(list_, [])
            unknown_tags.extend({"id": item["id"], "label": label, "list": list_, "name": name}
                                for name in item[list_] if name.split(":")[0] not in known[list_])

    for number, scene in enumerate(script["scenes"], 1):
        saved = identify(scene, meta["scenes"])
        scene["number"] = number
        tags(scene, saved, f"scene {number}", "locations")
        for shot_number, shot in enumerate(scene["shots"], 1):
            saved_shot = identify(shot, meta["shots"])
            shot["number"] = f"{number}.{shot_number}"
            tags(shot, saved_shot, f"shot {shot['number']}", "characters", "objects")
            _view_shot(shot, scene, saved_shot, meta, folder)
        scene["text"] = unit_text([(scene, scene["shots"])])
        scene["text_hash"] = _hash(["still", scene["text"]])
        scene["check"] = _view_check(saved, scene["text_hash"], known)
    for section in script["sections"]:
        identify(section, {})

    in_script = {shot["id"] for shot in shots_of(script)}
    return {
        "piece": piece, "title": script["title"] or piece, "synopsis": script["synopsis"], "type": meta["type"],
        "aspect_ratio": meta["aspect_ratio"], "image_model": meta["final_provider"], "script": strip_notes(text),
        "scenes": script["scenes"], "clips": _view_clips(script, meta, folder, pictures, known),
        "problems": _problems(script, known["characters"]), "unknown_tags": unknown_tags,
        "needs_ids": ids.count(None),
        "unlinked": [shown(file) for shot_id, saved in meta["shots"].items()
                     if shot_id not in in_script and (file := _file(folder, saved.get("final")))],
        "versions": list_versions(world, piece),
    }


def _problems(script: dict, characters: set) -> list[dict]:
    """Likely mistakes in the syntax, and who speaks without being a character of the world, by line."""
    strangers = {(shot["end"], line["cue"]) for shot in shots_of(script) for line in shot["dialogue"]
                 if not characters & speaker_names(line)}
    return sorted(script["lint"] + [{"line": line, "message": f"{cue} speaks but is not a character in this world."}
                                    for line, cue in strangers], key=lambda problem: problem["line"])


def _file(folder: Path, name: str | None) -> Path | None:
    return folder / name if name and (folder / name).is_file() else None


def _state(file: Path | None, current: bool) -> str:
    return "none" if not file else "current" if current else "out of date"


def _view_check(saved: dict, text_hash: str, known: dict[str, set]) -> dict | None:
    """A check, if it was made of the current text. ``again`` says why it should be made again, if it should."""
    check = saved.get("check")
    if not check or check["hash"] != text_hash:
        return None
    assets, warnings, again = check["assets"] or {}, check.get("warnings", []), None
    if missing := assets.get("missing_assets"):
        names = set().union(*known.values())
        assets = assets | {"missing_assets": [item for item in missing if item["name"] not in names]}
        if made := [item["name"] for item in missing if item["name"] in names]:
            again = f"it was made before the world had {', '.join(made)}"
    return {"text_leaves_out": check["missing"], "warnings": warnings,
            "again": "part of it failed" if warnings else again, **assets}


def _view_shot(shot: dict, scene: dict, saved: dict, meta: dict, folder: Path) -> None:
    shot["keyframe"] = saved.get("keyframe", True)
    # Dialogue is not drawn, so a new line leaves the frame as it is.
    shot["hash"] = _hash([scene["heading"], scene["summary"], scene["locations"], shot["action"], shot["characters"],
                          shot["objects"]])
    shot["text_hash"] = _hash([shot_text(shot), list(checks.FRAME_CHECKS)])
    file, check = _file(folder, saved.get("final")), saved.get("check") or {}
    shot["frame"] = _state(file, saved.get("final_hash") == shot["hash"]
                           and saved.get("final_ratio", meta["aspect_ratio"]) == meta["aspect_ratio"])
    shot["media"] = shown(file)
    shot["text_leaves_out"] = check["missing"] if check.get("hash") == shot["text_hash"] else None


def _view_clips(script: dict, meta: dict, folder: Path, pictures: dict, known: dict) -> list[dict]:
    if meta["type"] != "video":
        return []
    clips = []
    for number, section in enumerate(clip_sections(script) or [None], 1):
        parts = [(scene, shots) for scene in script["scenes"]
                 if (shots := [shot for shot in scene["shots"] if clip_of(script, shot) is section])]
        shots = [shot for _, shots in parts for shot in shots]
        clip_id, title = (section["id"], section["title"]) if section else (WHOLE_PIECE, script["title"])
        saved = meta["clips"].get(clip_id, {})
        seconds = saved.get("duration", VIDEO["default_seconds"])
        references, without_image = references_for(parts, pictures)
        references += [{"kind": "keyframe", "name": shot["id"], "path": shot["media"]["path"],
                        "label": f"key frame of shot {shot['number']}: {excerpt(shot['action'])}"}
                       for shot in shots if shot["keyframe"] and shot["frame"] == "current"]
        text, silent = unit_text(parts, title=title), unit_text(parts, dialogue=False)
        words = sum(len(line["text"].split()) for shot in shots for line in shot["dialogue"])
        file = _file(folder, saved.get("video"))
        clip = {
            "id": clip_id, "number": number, "title": title, "line": section and section["start"],
            "shots": [shot["id"] for shot in shots], "seconds": seconds,
            "price_usd": round(VIDEO["usd_per_second"] * seconds, 2),
            "spoken_seconds": round(words / WORDS_PER_SECOND, 1), "text": text, "silent_text": silent,
            "references": references, "without_image": without_image,
            "text_hash": _hash(["video", text, list(checks.CLIP_CHECKS)]),
            "hash": _clip_hash(silent, seconds, [ref | {"label": "key frame"} if ref["kind"] == "keyframe" else ref
                                                 for ref in references]),
            "media": shown(file),
        }
        clip["check"] = _view_check(saved, clip["text_hash"], known)
        # Older videos were saved with the number of each key frame's shot in the hash.
        made_from = (clip["hash"], _clip_hash(silent, seconds, references))
        clip["video"] = _state(file, saved.get("video_hash") in made_from
                               and saved.get("video_ratio", meta["aspect_ratio"]) == meta["aspect_ratio"])
        clip["next_steps"] = _next_steps(clip)
        clips.append(clip)
    return clips


def _clip_hash(silent: str, seconds: int, references: list[dict]) -> str:
    return _hash([silent, seconds, [(ref["label"], ref["path"]) for ref in references]])


def _next_steps(clip: dict) -> list[str]:
    """What to do for a clip, in order: what blocks its render first."""
    if not clip["shots"]:
        return ["Write the clip: a scene heading and its shots under this section."]
    steps = []
    if clip["without_image"]:
        steps.append(f"Generate an image for {', '.join(clip['without_image'])} (tagged, but with no image to send).")
    if not clip["check"]:
        steps.append("Check this clip: it tags its shots and lists what is missing before you pay for the render.")
    elif clip["check"]["again"]:
        steps.append(f"Check this clip again: {clip['check']['again']}.")
    if clip["check"] and (missing := clip["check"].get("missing_assets")):
        steps.append(f"Create the missing assets ({', '.join(item['name'] for item in missing)}), or write them out of "
                     "the clip.")
    if len(clip["references"]) > VIDEO["max_references"]:
        steps.append(f"Cut the references to {VIDEO['max_references']} (it has {len(clip['references'])}): leave out "
                     "key frames or remove tags.")
    if clip["spoken_seconds"] > clip["seconds"]:
        steps.append(f"Lengthen the clip to about {int(clip['spoken_seconds']) + 1} s: its lines take about "
                     f"{clip['spoken_seconds']} s to say.")
    if clip["video"] == "none":
        steps.append("Generate the clip.")
    elif clip["video"] == "out of date":
        steps.append("Regenerate the clip: its text, length, aspect ratio or references changed after it was made.")
    return steps or ["Done: the clip is up to date."]


def excerpt(text: str, limit: int = 120) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit - 3].rstrip() + "..."


def unit_text(parts: list[tuple], dialogue: bool = True, title: str = "") -> str:
    """The words of a clip or scene, as Fountain. ``parts``: each scene, with its shots that are in it."""
    lines = [f"# {title}", ""] if title else []
    for scene, shots in parts:
        lines += [scene["heading"], ""]
        if scene["summary"]:
            lines += [f"= {line}" for line in scene["summary"].split("\n")] + [""]
        for shot in shots:
            lines += [shot["action"], ""]
            for said in shot["dialogue"] if dialogue else []:
                lines += [said["cue"], *filter(None, [said["parenthetical"]]), said["text"], ""]
    return "\n".join(lines).strip()


def references_for(parts: list[tuple], pictures: dict) -> tuple[list[dict], list[str]]:
    """The images of every asset tagged on some shots and their scenes, and the tags that have no image yet."""
    tagged = {"locations": [name for scene, _ in parts for name in scene["locations"]],
              "characters": [name for _, shots in parts for shot in shots for name in shot["characters"]],
              "objects": [name for _, shots in parts for shot in shots for name in shot["objects"]]}
    references, without_image = [], []
    for kind, list_ in KINDS.items():
        for name in dict.fromkeys(tagged[list_]):
            if file := pictures[kind].get(name):
                references.append({"kind": kind, "name": name, "path": relative(file),
                                   "label": _reference_label(kind, name, file)})
            else:
                without_image.append(name)
    return references, without_image


def _reference_label(kind: str, name: str, file: Path) -> str:
    shows = f"{kind} design"
    if kind == "location":
        with Image.open(file) as image:
            if image.width > 2 * image.height:  # older ones may be a single view
                shows = "location panorama: the whole place; frame each shot on the part that fits"
    return f"{name.replace(':', ' ').replace('_', ' ')} ({shows})"


# --- writing the script ------------------------------------------------------------------------

def _give_ids(script: dict, meta: dict) -> None:
    """An id for every section, scene and shot without one, never one that still has files in ``piece.json``."""
    used = set()
    for item in noted(script):
        new = item["note"].get("id")
        while not new or new in used:
            new = secrets.token_hex(3)
            new = None if any(new in meta[entries] for entries in ("shots", "scenes", "clips")) else new
        item["note"]["id"] = new
        used.add(new)


def _carry(world: str, piece: str, text: str) -> tuple[dict, dict, dict]:
    """``text`` read, with the notes of the saved script on what is still in it. Returns it, ``piece.json`` and what
    changed."""
    saved, meta = read_piece(world, piece)
    old, new = parse(saved), parse(strip_notes(text))
    changes = carry_notes(old, new)

    def frames(ids: list) -> int:
        return sum(1 for shot_id in ids if meta["shots"].get(shot_id, {}).get("final"))

    def clip_titles(script: dict) -> dict:
        return {section["note"].get("id"): section["title"] for section in clip_sections(script)} or {
            WHOLE_PIECE: script["title"] or piece}

    changes |= {"frames_out_of_date": frames(changes.pop("edited")), "frames_removed": frames(changes.pop("gone")),
                "clips_removed": [title for clip_id, title in clip_titles(old).items()
                                  if clip_id not in clip_titles(new) and meta["clips"].get(clip_id, {}).get("video")]}
    return new, meta, changes


def preview_script(world: str, piece: str, text: str) -> dict:
    """What saving ``text`` would change, its likely mistakes, and its ``elements`` to show. Writes nothing."""
    new, _, changes = _carry(world, piece, text)
    characters = {asset["name"] for asset in read_world(world)["characters"]}
    return {"changes": changes, "problems": _problems(new, characters), "elements": new["elements"]}


def save_script(world: str, piece: str, text: str) -> dict:
    """Replace the script, keeping the ids and tags of what is still in it. Returns what changed."""
    with LOCK:
        new, meta, changes = _carry(world, piece, text)
        _give_ids(new, meta)
        _write_script(world, piece, write_notes(text, new))
    return changes


def reprocess(world: str, piece: str) -> None:
    """Read the file as it is on disk (it may have been edited elsewhere) and give what has no id one."""
    with changing(world, piece) as (script, meta):
        _give_ids(script, meta)


def list_versions(world: str, piece: str) -> list[dict]:
    """The scripts replaced so far, newest first."""
    files = sorted((piece_folder(world, piece) / ".versions").glob("*.fountain"), reverse=True)
    return [{"name": file.stem, "saved_at": f"{datetime.strptime(file.stem, '%Y%m%d-%H%M%S-%f'):%Y-%m-%d %H:%M} UTC"}
            for file in files]


def _version(world: str, piece: str, version: str) -> str:
    file = piece_folder(world, piece) / ".versions" / f"{Path(version).name}.fountain"
    if not file.is_file():
        raise ValueError(f"no version {version!r}")
    return file.read_text()


def read_version(world: str, piece: str, version: str) -> str:
    return strip_notes(_version(world, piece, version))


def restore_version(world: str, piece: str, version: str) -> None:
    with LOCK:
        _write_script(world, piece, _version(world, piece, version))


def create_piece(world: str, title: str = "", synopsis: str = "", aspect_ratio: str = "landscape",
                 type: str = "video", text: str | None = None) -> str:
    """A new piece named after its title (given, or on the title page of ``text``), from its type's template or from
    ``text``."""
    text = strip_notes(text) if text else TEMPLATES[type]
    titled = parse(text)["title"]
    title = " ".join((title or titled).split())
    if not titled:
        page = [f"Title: {title}"] + ["Synopsis:"] * bool(synopsis.strip())
        page += [f"    {line.strip()}" for line in synopsis.splitlines() if line.strip()]
        text = "\n".join(page) + "\n\n" + text.lstrip()
    script = parse(text)
    meta = {"created": datetime.now(timezone.utc).isoformat(), "type": type, "aspect_ratio": aspect_ratio,
            "shots": {}, "scenes": {}, "clips": {}}
    _give_ids(script, meta)
    folder = new_folder(world_folder(world) / "pieces", title, "piece")
    folder.mkdir(parents=True)
    write(folder / "script.fountain", write_notes(text, script))
    write(folder / "piece.json", meta)
    return folder.name


def delete_piece(world: str, piece: str) -> None:
    discard(piece_folder(world, piece))


# --- what is not in the script: tags, lengths, settings, renders ------------------------------------

def edit_piece(world: str, piece: str, clips: list[dict] = (), scenes: list[dict] = (), shots: list[dict] = (),
               aspect_ratio: str | None = None, type: str | None = None, image_model: str | None = None) -> None:
    """Change what is given. ``clips``: ``id`` and ``seconds``. ``scenes``: ``id`` and ``locations``. ``shots``: ``id``
    and any of ``characters``, ``objects`` and ``keyframe``. A check never changes tags set here."""
    with changing(world, piece) as (script, meta):
        notes = {item["note"].get("id"): item["note"] for item in noted(script)} | {WHOLE_PIECE: {}}

        def note(edit: dict) -> dict:
            if edit["id"] not in notes:
                raise _not_found(edit["id"])
            return notes[edit["id"]]

        settings = {"aspect_ratio": aspect_ratio, "type": type, "final_provider": image_model}
        meta |= {key: value for key, value in settings.items() if value}
        for edit in clips:
            note(edit)
            if not VIDEO["min_seconds"] <= edit["seconds"] <= VIDEO["max_seconds"]:
                raise ValueError(f"A clip is {VIDEO['min_seconds']} to {VIDEO['max_seconds']} seconds long.")
            meta["clips"].setdefault(edit["id"], {})["duration"] = edit["seconds"]
        for edit in scenes:
            note(edit)["locations"] = edit["locations"]
            meta["scenes"].setdefault(edit["id"], {})["tags_manual"] = True
        for edit in shots:
            saved = meta["shots"].setdefault(edit["id"], {})
            tags = {list_: edit[list_] for list_ in ("characters", "objects") if edit.get(list_) is not None}
            if tags:
                note(edit).update({"characters": [], "objects": []} | note(edit) | tags)
                saved["tags_manual"] = True
            if edit.get("keyframe") is not None:
                note(edit)
                saved["keyframe"] = edit["keyframe"]


def save_render(world: str, piece: str, entries: str, item_id: str, **saved) -> None:
    """Remember what was rendered for a shot or clip. ``entries`` is ``shots`` or ``clips``."""
    with changing(world, piece) as (_, meta):
        meta[entries].setdefault(item_id, {}).update(saved)


def check(world: str, piece: str, unit_id: str) -> list[str]:
    """Check a clip (or a still piece's scene) before rendering it: add the tags the models find and save what they say
    is missing. Returns warnings when one of the two models failed; raises when both did."""
    view = view_piece(world, piece)
    video = view["type"] == "video"
    unit = find(view["clips"] if video else view["scenes"], unit_id)
    chosen = unit["shots"] if video else [shot["id"] for shot in unit["shots"]]
    scenes = [scene | {"shots": shots} for scene in view["scenes"]
              if (shots := [shot for shot in scene["shots"] if shot["id"] in chosen])]
    if not chosen or None in chosen:
        raise ValueError("There is nothing to check yet: write its shots and save the script first.")
    words = unit_text([(scene, scene["shots"]) for scene in scenes])
    data = read_world(world)
    with ThreadPoolExecutor(2) as pool:
        jobs = {"Jev (tags and readiness)": pool.submit(checks.tag_and_question, data, scenes,
                                                        unit["silent_text"] if video else None),
                "Gemini (asset list)": pool.submit(checks.ask_gemini, data, words, "video" if video else "image")}
    warnings = [f"{who} failed: {job.exception()}" for who, job in jobs.items() if job.exception()]
    if len(warnings) == 2:
        raise RuntimeError("; ".join(warnings))
    jev, gemini = (None if job.exception() else job.result() for job in jobs.values())
    with changing(world, piece) as (script, meta):
        if jev:
            _add_tags(script, jev, meta)
            for shot in shots_of(view):
                if shot["id"] in jev["left_out"]:
                    meta["shots"].setdefault(shot["id"], {})["check"] = {
                        "hash": shot["text_hash"], "missing": jev["left_out"][shot["id"]]}
        meta["clips" if video else "scenes"].setdefault(unit_id, {})["check"] = {
            "hash": unit["text_hash"], "at": now(), "missing": jev["left_out"].get(None) if jev else None,
            "assets": gemini, "warnings": warnings}
    return warnings


def _add_tags(script: dict, jev: dict, meta: dict) -> None:
    """Only adds: a scene keeps the location it has, a shot every tag it has. Tags set by hand while the models were
    answering stay as they are."""
    def by_hand(item: dict, entries: str) -> bool:
        return meta[entries].get(item["note"].get("id"), {}).get("tags_manual", False)

    for scene in script["scenes"]:
        if (found := jev["locations"].get(scene["note"].get("id"))) and not by_hand(scene, "scenes"):
            scene["note"]["locations"] = scene["note"].get("locations") or found
        for shot in scene["shots"]:
            if by_hand(shot, "shots"):
                continue
            for list_, names in jev["cast"].get(shot["note"].get("id"), {}).items():
                tags = shot["note"].get(list_, [])
                have = {name.split(":")[0] for name in tags}
                shot["note"][list_] = tags + [name for name in names if name.split(":")[0] not in have]


# --- every piece of a world ------------------------------------------------------------------------

def _pieces(world: str) -> list[str]:
    """Every piece. A folder without a script (a copy cut short) is none, and must not hide the others."""
    parent = world_folder(world) / "pieces"
    return [piece for piece in folders(parent) if (parent / piece / "script.fountain").is_file()]


def survey(world: str) -> tuple[list[dict], dict]:
    """A summary of each piece, newest first; and by list and name (``mara``, ``mara:older``), how many shots or
    scenes use an asset and in which pieces."""
    pieces, used = [], {list_: defaultdict(lambda: {"count": 0, "pieces": []}) for list_ in KINDS.values()}
    for piece in _pieces(world):
        text, meta = read_piece(world, piece)
        script = parse(text)
        title = script["title"] or piece
        pieces.append({
            "name": piece, "title": title, "synopsis": script["synopsis"], "type": meta["type"],
            "created": meta["created"], "scene_count": len(script["scenes"]), "shot_count": len(shots_of(script)),
            "clip_count": len(clip_sections(script)) or 1 if meta["type"] == "video" else 0})
        for item in noted(script):
            for list_ in KINDS.values():
                for name in item["note"].get(list_, []):
                    for key in {name, name.split(":")[0]}:
                        use = used[list_][key]
                        use["count"] += 1
                        use["pieces"] += [title] * (title not in use["pieces"])
    pieces.sort(key=lambda piece: (piece["created"], [int(part) if part.isdigit() else 0 for part in
                                                      re.split(r"(\d+)", piece["name"])]), reverse=True)
    return pieces, used


def views(world: str) -> dict[str, dict]:
    """Every piece as it is now: what a rename or a delete needs from ``before`` it, to keep current what was."""
    return {piece: view_piece(world, piece) for piece in _pieces(world)}


def follow_world(world: str, before: dict) -> None:
    """After a world got the name ``world``: the paths of its images changed, and nothing else."""
    for piece, was in before.items():
        text, meta = read_piece(world, piece)
        _keep_current(world, piece, text, meta, was)
        write(piece_folder(world, piece) / "piece.json", meta)


def rename_asset(world: str, kind: str, old: str, new: str, before: dict) -> None:
    """Follow a renamed asset in every script: its tags, and a character's dialogue."""
    _retag(world, kind, before, lambda tag: new + tag[len(old):] if tag.split(":")[0] == old else tag,
           cues=(old, new) if kind == "character" else None)


def forget_asset(world: str, kind: str, name: str, variation: str | None, before: dict) -> None:
    """Drop the tags of a deleted asset; those of a deleted variation fall back to the asset's preferred image."""
    if variation:
        _retag(world, kind, before, lambda tag: name if tag == f"{name}:{variation}" else tag)
    else:
        _retag(world, kind, before, lambda tag: None if tag.split(":")[0] == name else tag)


def _retag(world: str, kind: str, before: dict, change: Callable, cues: tuple | None = None) -> None:
    """Apply ``change`` to every tag of one kind in every script (``None`` drops it). What was current ``before`` stays
    current: it still shows the same design."""
    list_ = KINDS[kind]
    for piece, was in before.items():
        with LOCK:
            text, meta = read_piece(world, piece)
            script = parse(text)
            for note in (item["note"] for item in noted(script) if list_ in item["note"]):
                note[list_] = list(dict.fromkeys(filter(None, map(change, note[list_]))))
            words = strip_notes(text)
            renamed = rename_cues(words, *cues) if cues else words
            retagged = write_notes(renamed, script)
            if retagged == text:
                continue
            _keep_current(world, piece, retagged, meta, was)
            _write_script(world, piece, retagged, keep_version=renamed != words)
            write(piece_folder(world, piece) / "piece.json", meta)


def _keep_current(world: str, piece: str, text: str, meta: dict, before: dict) -> None:
    """Mark in ``meta`` that what was current ``before`` was made from the piece as it is now, with ``text``."""
    for _ in range(2):  # a clip's key frames are its references only once they are current
        _mark_current(before, _view(world, piece, text, meta), meta)


def _mark_current(before: dict, after: dict, meta: dict) -> None:
    for was, shot in zip(shots_of(before), shots_of(after)):
        if was["frame"] == "current":
            meta["shots"][shot["id"]]["final_hash"] = shot["hash"]
        if was["text_leaves_out"] is not None:
            meta["shots"][shot["id"]]["check"]["hash"] = shot["text_hash"]
    for was, scene in zip(before["scenes"], after["scenes"]):
        if was["check"]:
            meta["scenes"][scene["id"]]["check"]["hash"] = scene["text_hash"]
    for was, clip in zip(before["clips"], after["clips"]):
        if was["video"] == "current":
            meta["clips"][clip["id"]]["video_hash"] = clip["hash"]
        if was["check"]:
            meta["clips"][clip["id"]]["check"]["hash"] = clip["text_hash"]
