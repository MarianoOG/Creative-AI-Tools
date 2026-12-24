"""The data folder: where everything is saved, and how it is written.

One process owns the folder, so one lock is enough: hold :data:`LOCK` across every read, change and write.
Nothing here ever deletes a file: :func:`discard` moves a folder into a hidden ``.deleted/`` beside it.
"""

import json
import os
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv

from app.fountain import slug

load_dotenv(Path(__file__).resolve().parents[1] / ".env")

#: ``data/`` at the repository root, unless ``DATA_DIR`` says otherwise. The frontend reads the same folder.
DATA_DIR = Path(os.environ.get("DATA_DIR") or Path(__file__).resolve().parents[3] / "data").resolve()
WORLDS_DIR = DATA_DIR / "assets"
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp"}
LOCK = threading.RLock()


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def relative(path: Path) -> str:
    """A path as the frontend and the links name it: from ``DATA_DIR``."""
    return path.resolve().relative_to(DATA_DIR).as_posix()


def media_file(path: str) -> Path:
    """The image or video at a path from :func:`relative`. Refuses anything else."""
    file = (DATA_DIR / path).resolve()
    if not file.is_relative_to(DATA_DIR) or file.suffix.lower() not in IMAGE_SUFFIXES | {".mp4"} or not file.is_file():
        raise ValueError(f"no image or video at {path!r}")
    return file


def write(path: Path, content) -> None:
    """Save text or JSON in one step, so a reader never sees half a file."""
    if not isinstance(content, str):
        content = json.dumps(content, indent=2, ensure_ascii=False) + "\n"
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex[:8]}.tmp")
    temporary.write_text(content)
    temporary.replace(path)


def save_media(directory: Path, name: str, data: bytes) -> Path:
    """Save an image or video under a new, unique name, so nothing is ever overwritten."""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{uuid.uuid4().hex[:8]}-{name}"
    path.write_bytes(data)
    return path


def folders(parent: Path) -> list[str]:
    return sorted(p.name for p in parent.glob("*") if p.is_dir() and not p.name.startswith("."))


def find_folder(parent: Path, name: str, what: str) -> Path:
    if not name or name != slug(name) or not (parent / name).is_dir():
        raise ValueError(f"no {what} called {name!r}")
    return parent / name


def new_folder(parent: Path, name: str, what: str) -> Path:
    """Where a new ``what`` goes (not created yet). Refuses a name that is empty or taken."""
    if not slug(name):
        raise ValueError(f"A {what} name needs at least one letter or digit.")
    if (parent / slug(name)).exists():
        raise ValueError(f"A {what} called {slug(name)!r} already exists.")
    return parent / slug(name)


def discard(folder: Path) -> None:
    trash = folder.parent / ".deleted"
    trash.mkdir(exist_ok=True)
    folder.rename(trash / f"{folder.name}-{uuid.uuid4().hex[:8]}")
