"""What every router shares: turning the library's errors into HTTP ones."""

from __future__ import annotations

import threading
import time
from contextlib import contextmanager
from typing import Any, Callable, Dict, Hashable, Iterable, Iterator, List

from fastapi import HTTPException

from app.assets.worlds import list_worlds


def call(fn: Callable, *args, **kwargs):
    """Run ``fn``, answering 400 with the reason when it refuses (raises ``ValueError``)."""
    try:
        return fn(*args, **kwargs)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


def check_world(world: str) -> None:
    if world not in list_worlds():
        raise HTTPException(404, f"no world called {world!r}")


@contextmanager
def provider_errors(provider: str) -> Iterator[None]:
    """Answer 502 with the reason when a render fails, whatever the provider raised."""
    try:
        yield
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(502, f"{provider}: {exc}") from exc


#: What is rendering right now, so a second click (or a second tab) never pays for the same render twice.
_rendering: set = set()
_rendering_lock = threading.Lock()
#: The same renders as the pages show them, by id: who asked for what, and when it started.
_active: Dict[int, Dict] = {}


@contextmanager
def rendering(keys: Iterable[Hashable], what: str, **info: Any) -> Iterator[None]:
    """Hold ``keys`` while their render runs. Answers 409 if any of them is already rendering.

    ``info`` (``world``, and ``piece``, ``kind`` and ``unit`` for a piece's render) is listed by
    :func:`active_renders` while it runs, with ``what`` and the time it started."""
    keys = set(keys)
    with _rendering_lock:
        if keys & _rendering:
            raise HTTPException(409, f"{what} is already rendering. Wait for it to finish.")
        _rendering.update(keys)
        entry = {"what": what, "started": time.time(), **info}
        _active[id(entry)] = entry
    try:
        yield
    finally:
        with _rendering_lock:
            _rendering.difference_update(keys)
            _active.pop(id(entry), None)


def active_renders(world: str) -> List[Dict]:
    """What is rendering in ``world`` now, oldest first, each with ``seconds`` since it started."""
    now = time.time()
    with _rendering_lock:
        entries = [dict(entry) for entry in _active.values() if entry.get("world") == world]
    for entry in entries:
        entry["seconds"] = int(now - entry.pop("started"))
    return sorted(entries, key=lambda entry: -entry["seconds"])
