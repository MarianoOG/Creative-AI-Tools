"""Worlds: a style, and the characters, locations and objects drawn in it.

    <world>/world.json        style, context, characters, locations, objects
    <world>/characters/ ...   the images, one folder per kind
    <world>/references/       images uploaded as inspiration
    <world>/cost_log.jsonl    what every render cost
    <world>/pieces/           see pieces.py

An asset is a name and its variations, at least one, one of them ``preferred``. Every variation is made the same way,
the first one too: a whole description, uploaded references, and an image. ``based_on`` names the variation whose image
it is drawn from, if any; when that one is deleted, ``design`` keeps the file of its image. Scripts name an asset
(``mara``, its preferred image) or a variation (``mara:older``).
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
#: The variation an asset starts with, unless it is given another name.
FIRST = "original"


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
        if "description" in asset:
            _convert(asset)
        for variation in asset["variations"]:
            variation |= {"provider": "", "image": None, "based_on": None, "design": None,
                          "references": []} | variation
        if not named(asset["variations"], asset.get("preferred")):
            asset["preferred"] = asset["variations"][0]["name"]
    return data


def _convert(asset: dict) -> None:
    """An asset saved when it had the description, and a variation only what was different from the preferred one."""
    description, waiting = asset.pop("description"), asset.pop("references", [])
    if not asset.setdefault("variations", []):
        asset["variations"] = [{"name": FIRST, "description": description, "references": waiting}]
        return
    main = named(asset["variations"], asset.get("preferred")) or asset["variations"][0]
    for variation in asset["variations"]:
        change = variation.get("description") or (f"Version: {variation['name']}" if variation is not main else "")
        variation["description"] = "\n\n".join(filter(None, [description, change]))
        variation["based_on"] = None if variation is main else main["name"]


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


def preferred(asset: dict) -> dict:
    return named(asset["variations"], asset["preferred"])


def image_file(world: str, kind: str, variation: dict) -> Path | None:
    """The image of a variation, if it has one and it is on disk."""
    file = variation["image"] and world_folder(world) / KINDS[kind] / variation["image"]
    return file if file and file.is_file() else None


def design_file(world: str, kind: str, asset: dict, variation: dict) -> Path | None:
    """The image a variation is drawn from: of the one it is based on, or kept from one that was deleted."""
    if variation["based_on"]:
        return image_file(world, kind, find_variation(asset, variation["based_on"]))
    return image_file(world, kind, {"image": variation["design"]})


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


def create_asset(world: str, kind: Kind, name: str, description: str, variation: str = FIRST,
                 based_on: str | None = None) -> dict:
    """A new asset or, with ``based_on`` (one of its variations), a new variation of the one called ``name``. It has no
    image yet. Returns its ``name`` and ``variation`` as saved."""
    if not slug(name) or not slug(variation) or not description.strip():
        raise ValueError("An asset needs a name and a variation name (with letters or digits), and a description.")
    with changing(world) as data:
        new = {"name": slug(variation), "description": description.strip()}
        if based_on:
            asset = find_asset(data, kind, name)
            if called(asset["variations"], variation):
                raise ValueError(f"{asset['name']!r} already has a variation called {new['name']!r}.")
            asset["variations"].append(new | {"based_on": find_variation(asset, based_on)["name"]})
        elif existing := called(data[KINDS[kind]], name):
            raise ValueError(f"The {kind} {existing['name']!r} already exists. To make another version of it, open it "
                             "and start a new variation.")
        else:
            asset = {"name": slug(name), "variations": [new]}
            data[KINDS[kind]].append(asset)
        return {"name": asset["name"], "variation": new["name"]}


def edit_asset(world: str, kind: Kind, name: str, variation: str | None = None, description: str | None = None,
               preferred: str | None = None, new_name: str | None = None) -> str:
    """Change what is given: the ``description`` of a ``variation`` (without one, of the preferred), which one is
    ``preferred``, or the asset's name. Returns its (new) name. Scripts still say the old one: see
    ``actions.edit_asset``."""
    with changing(world) as data:
        asset = find_asset(data, kind, name)
        if description is not None:
            if not description.strip():
                raise ValueError("The description must not be empty.")
            find_variation(asset, variation or asset["preferred"])["description"] = description.strip()
        if preferred:
            asset["preferred"] = find_variation(asset, preferred)["name"]
        if new_name and slug(new_name) != asset["name"]:
            if not slug(new_name) or named(data[KINDS[kind]], slug(new_name)):
                raise ValueError(f"{new_name!r} is not a name that is free.")
            asset["name"] = slug(new_name)
        return asset["name"]


def delete_asset(world: str, kind: Kind, name: str, variation: str | None = None) -> None:
    """Take an asset, or one of its variations, out of ``world.json``. Its images stay on disk, and what was
    drawn from a deleted variation is still drawn from its image."""
    with changing(world) as data:
        asset = find_asset(data, kind, name)
        if not variation:
            data[KINDS[kind]].remove(asset)
            return
        gone = find_variation(asset, variation)
        asset["variations"].remove(gone)
        for other in asset["variations"]:
            if other["based_on"] == gone["name"]:
                kept = {"based_on": None, "design": gone["image"]} if image_file(world, kind, gone) else gone
                other |= {key: kept[key] for key in ("based_on", "design")}


def save_image(world: str, kind: str, name: str, variation: str, provider: str, image: str) -> None:
    """Give a variation the image that was rendered for it. What was edited meanwhile stays."""
    with changing(world) as data:
        find_variation(find_asset(data, kind, name), variation).update(provider=provider, image=image)


# --- references: uploaded images that inspire a variation ---------------------------------

def reference_files(world: str, variation: dict) -> list[Path]:
    files = [world_folder(world) / "references" / name for name in variation["references"]]
    return [file for file in files if file.is_file()]


def save_reference(world: str, name: str, data: bytes, suffix: str = ".jpg") -> Path:
    return save_media(world_folder(world) / "references", f"{slug(name)}-ref{suffix}", data)


def edit_references(world: str, kind: Kind, name: str, variation: str, add: str | None = None,
                    remove: str | None = None) -> None:
    """Add a file of ``references/`` to a variation, or take one off it: also the ``design`` it kept."""
    with changing(world) as data:
        holder = find_variation(find_asset(data, kind, name), variation)
        if remove and remove == holder["design"]:
            holder["design"] = None
        elif remove and remove not in holder["references"]:
            raise ValueError(f"{name!r} has no reference called {remove!r}")
        holder["references"] = [ref for ref in holder["references"] if ref != remove] + ([add] if add else [])
