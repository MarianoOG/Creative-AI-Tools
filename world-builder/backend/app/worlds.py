"""Worlds: a style, and the characters, locations and objects drawn in it.

    <world>/world.json        style, context, characters, locations, objects
    <world>/characters/ ...   the images, one folder per kind
    <world>/references/       images uploaded as inspiration
    <world>/cost_log.jsonl    what every render cost
    <world>/pieces/           see pieces.py

An asset has a name, a description and named variations, one of them ``preferred``. Scripts name an asset
(``mara``, its preferred image) or one of its variations (``mara:older``).
"""

import json
from contextlib import contextmanager
from pathlib import Path
from typing import Literal

from app.files import LOCK, WORLDS_DIR, discard, find_folder, folders, new_folder, now, save_media, write
from app.fountain import old_slug, slug

#: Kind of asset -> its list in ``world.json`` and its folder.
KINDS = {"character": "characters", "location": "locations", "object": "objects"}
Kind = Literal["character", "location", "object"]


# --- worlds ------------------------------------------------------------------------

def world_folder(world: str) -> Path:
    return find_folder(WORLDS_DIR, world, "world")


def list_worlds() -> list[str]:
    """Every world, from A to Z. The first run starts with one called ``default``."""
    if found := [name for name in folders(WORLDS_DIR) if (WORLDS_DIR / name / "world.json").is_file()]:
        return found
    (WORLDS_DIR / "default").mkdir(parents=True, exist_ok=True)  # may be there, left without its world.json
    write(WORLDS_DIR / "default" / "world.json", {"style": ""})
    return ["default"]


def read_world(world: str) -> dict:
    file = world_folder(world) / "world.json"
    data = {"style": "", "context": ""} | {list_: [] for list_ in KINDS.values()} | json.loads(file.read_text())
    for asset in (asset for list_ in KINDS.values() for asset in data[list_]):
        asset |= {"description": "", "preferred": None, "variations": [], "references": []} | asset
        for variation in asset["variations"]:
            variation |= {"description": "", "provider": "", "references": []} | variation
        if not named(asset["variations"], asset["preferred"]):
            asset["preferred"] = asset["variations"][0]["name"] if asset["variations"] else None
    return data


@contextmanager
def changing(world: str):
    """``world.json`` to change: read, handed over and saved, with nobody else in between."""
    with LOCK:
        data = read_world(world)
        yield data
        write(world_folder(world) / "world.json", data)


def create_world(name: str, style: str = "") -> str:
    folder = new_folder(WORLDS_DIR, name, "world")
    folder.mkdir(parents=True)
    write(folder / "world.json", {"style": style.strip()})
    return folder.name


def edit_world(world: str, style: str | None = None, context: str | None = None, new_name: str | None = None) -> str:
    """Change what is given. Returns the world's (new) name."""
    renamed = new_folder(WORLDS_DIR, new_name, "world") if new_name and slug(new_name) != world else None
    with changing(world) as data:
        data |= {key: value.strip() for key, value in (("style", style), ("context", context)) if value is not None}
    return world_folder(world).rename(renamed).name if renamed else world


def delete_world(world: str) -> None:
    if list_worlds() == [world]:
        raise ValueError("The last world cannot be deleted.")
    discard(world_folder(world))


# --- costs --------------------------------------------------------------------------

def log_cost(world: str, kind: str, label: str, provider: str, usd: float, estimated: bool = False) -> None:
    """Add one render to the world's log. ``kind`` is an asset's, ``final`` (a frame) or ``video``."""
    entry = {"at": now(), "asset_type": kind, "label": label, "provider": provider, "usd": round(usd, 6),
             "estimated": estimated}
    file = world_folder(world) / "cost_log.jsonl"
    with LOCK:
        cut = file.is_file() and file.read_bytes()[-1:] not in (b"", b"\n")  # a write was interrupted
        with file.open("a") as log:
            log.write("\n" * cut + json.dumps(entry) + "\n")


def read_costs(world: str) -> list[dict]:
    """What every render in the world cost, newest first. A line cut short by an interrupted write is skipped."""
    log = world_folder(world) / "cost_log.jsonl"
    costs = []
    for line in reversed(log.read_text().splitlines()) if log.is_file() else []:
        try:
            costs.append(json.loads(line))
        except ValueError:
            continue
    return costs


# --- assets --------------------------------------------------------------------------

def named(items: list[dict], name: str | None) -> dict | None:
    return next((item for item in items if item["name"] == name), None)


def called(items: list[dict], name: str) -> dict | None:
    """The one people call ``name``, also when it was saved before names kept the letters of their accents."""
    return named(items, slug(name)) or named(items, old_slug(name))


def find_asset(data: dict, kind: str, name: str) -> dict:
    if asset := called(data[KINDS[kind]], name):
        return asset
    raise ValueError(f"no {kind} called {name!r}")


def find_variation(asset: dict, name: str) -> dict:
    if variation := called(asset["variations"], name):
        return variation
    raise ValueError(f"{asset['name']!r} has no variation called {name!r}")


def image_file(world: str, kind: str, variation: dict | None) -> Path | None:
    """The image of a variation, if it is on disk."""
    file = variation and world_folder(world) / KINDS[kind] / variation["image"]
    return file if file and file.is_file() else None


def images(world: str) -> dict[str, dict[str, Path]]:
    """Kind -> what a script calls each image (``mara`` for the preferred one, ``mara:older``) -> its file."""
    found = {kind: {} for kind in KINDS}
    data = read_world(world)
    for kind, list_ in KINDS.items():
        for asset in data[list_]:
            for variation in asset["variations"]:
                if file := image_file(world, kind, variation):
                    found[kind][f"{asset['name']}:{variation['name']}"] = file
                    if variation["name"] == asset["preferred"]:
                        found[kind][asset["name"]] = file
    return found


def create_asset(world: str, kind: Kind, name: str, description: str) -> str:
    """A new asset, with no image yet."""
    if not slug(name) or not description.strip():
        raise ValueError("An asset needs a name (with letters or digits) and a description.")
    with changing(world) as data:
        if existing := called(data[KINDS[kind]], name):
            raise ValueError(f"The {kind} {existing['name']!r} already exists.")
        name = slug(name)
        data[KINDS[kind]].append({"name": name, "description": description.strip()})
    return name


def edit_asset(world: str, kind: Kind, name: str, description: str | None = None, preferred: str | None = None,
               new_name: str | None = None) -> str:
    """Change what is given. Returns its (new) name. Scripts still say the old one: see ``actions.edit_asset``."""
    with changing(world) as data:
        asset = find_asset(data, kind, name)
        if preferred:
            asset["preferred"] = find_variation(asset, preferred)["name"]
        if description is not None:
            if not description.strip():
                raise ValueError("The description must not be empty.")
            asset["description"] = description.strip()
        if new_name and slug(new_name) != asset["name"]:
            if not slug(new_name) or named(data[KINDS[kind]], slug(new_name)):
                raise ValueError(f"{new_name!r} is not a name that is free.")
            asset["name"] = slug(new_name)
        return asset["name"]


def delete_asset(world: str, kind: Kind, name: str, variation: str | None = None) -> None:
    """Take an asset, or one of its variations, out of ``world.json``. Its images stay on disk."""
    with changing(world) as data:
        asset = find_asset(data, kind, name)
        if not variation:
            data[KINDS[kind]].remove(asset)
            return
        asset["variations"].remove(find_variation(asset, variation))


def save_variation(world: str, kind: str, name: str, variation: dict) -> None:
    """Add a rendered variation, or replace the one with its name. The first one is preferred, and takes over the
    references that waited for it."""
    with changing(world) as data:
        asset = find_asset(data, kind, name)
        if existing := named(asset["variations"], variation["name"]):
            existing.update(variation)
        else:
            asset["variations"].append(variation)
        asset["references"] = []


# --- references: uploaded images that inspire an asset -----------------------------------

def references_of(asset: dict) -> dict:
    """What holds an asset's references: its preferred variation, or the asset itself until it has one."""
    return named(asset["variations"], asset["preferred"]) or asset


def reference_files(world: str, holder: dict) -> list[Path]:
    files = [world_folder(world) / "references" / name for name in holder["references"]]
    return [file for file in files if file.is_file()]


def save_reference(world: str, name: str, data: bytes, suffix: str = ".jpg") -> Path:
    return save_media(world_folder(world) / "references", f"{slug(name)}-ref{suffix}", data)


def edit_references(world: str, kind: Kind, name: str, add: str | None = None, remove: str | None = None) -> None:
    """Add a file of ``references/`` to an asset, or take one off it."""
    with changing(world) as data:
        holder = references_of(find_asset(data, kind, name))
        if remove and remove not in holder["references"]:
            raise ValueError(f"{name!r} has no reference called {remove!r}")
        holder["references"] = [ref for ref in holder["references"] if ref != remove] + ([add] if add else [])
