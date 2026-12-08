"""What every router shares: turning the library's errors into HTTP ones."""

from __future__ import annotations

import threading
from contextlib import contextmanager
from typing import Callable, Hashable, Iterable, Iterator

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


@contextmanager
def rendering(keys: Iterable[Hashable], what: str) -> Iterator[None]:
    """Hold ``keys`` while their render runs. Answers 409 if any of them is already rendering."""
    keys = set(keys)
    with _rendering_lock:
        if keys & _rendering:
            raise HTTPException(409, f"{what} is already rendering. Wait for it to finish.")
        _rendering.update(keys)
    try:
        yield
    finally:
        with _rendering_lock:
            _rendering.difference_update(keys)
