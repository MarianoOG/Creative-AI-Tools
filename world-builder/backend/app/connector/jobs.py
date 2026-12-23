"""Renders started from a conversation: they run in the background, because a clip takes longer than a tool call can.

A job calls the same functions as the HTTP API, one after another. What is queued, running and finished is kept
in memory only: a finished render is in the world's files, and a restart loses nothing else.
"""

from __future__ import annotations

import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from typing import Callable, Dict, Hashable, List, Optional

from fastapi import HTTPException

from app.routers.common import active_renders

#: How many jobs run at once; the rest wait their turn. Provider rate limits are the ceiling.
PARALLEL_JOBS = 8
#: How many finished jobs are remembered.
HISTORY = 100


@dataclass
class Job:
    world: str
    #: What it renders (kind, piece, unit): never twice at once.
    key: Hashable
    label: str
    steps: List[Callable[[], object]]
    piece: Optional[str] = None
    kind: str = ""
    unit: str = ""
    error: Optional[str] = None
    finished: Optional[float] = None
    future: Future = field(default_factory=Future)

    def run(self) -> None:
        try:
            for step in self.steps:
                result = step()
                # A regenerate reports a failed render as a warning.
                if isinstance(result, dict) and result.get("warning"):
                    raise RuntimeError(result["warning"])
        except HTTPException as exc:
            self.error = str(exc.detail)
        except Exception as exc:
            self.error = str(exc) or type(exc).__name__
        finally:
            self.finished = time.time()


_pool = ThreadPoolExecutor(PARALLEL_JOBS, thread_name_prefix="render")
_jobs: List[Job] = []
_lock = threading.Lock()


def start(jobs: List[Job]) -> None:
    """Start every job, or none if one of them is already on its way. Waits a moment, so a render that is refused
    right away (no style, no check) already has its ``error`` when this returns."""
    with _lock:
        waiting = {(job.world, job.key) for job in _jobs if job.finished is None}
        for job in jobs:
            if (job.world, job.key) in waiting:
                raise ValueError(f"{job.label} is already rendering. Nothing was started.")
            waiting.add((job.world, job.key))
        finished = [job for job in _jobs if job.finished is not None]
        for old in finished[:max(0, len(finished) - HISTORY)]:
            _jobs.remove(old)
        for job in jobs:
            job.future = _pool.submit(job.run)
            _jobs.append(job)
    wait([job.future for job in jobs], timeout=1.5)


def rendering(world: str) -> List[Dict]:
    """What is rendering in ``world`` (whoever asked for it), then what waits for its turn."""
    with _lock:
        queued = [job for job in _jobs if job.world == world and job.finished is None and not job.future.running()]
    return active_renders(world) + [{"what": job.label, "kind": job.kind, "piece": job.piece, "unit": job.unit,
                                     "queued": True} for job in queued]


def unfinished(world: str) -> bool:
    with _lock:
        mine = any(job.world == world and job.finished is None for job in _jobs)
    return mine or bool(active_renders(world))


def results(world: str) -> List[Dict]:
    """How the last job of each thing ended, newest first: ``what``, ``minutes_ago`` and its ``error`` if it failed."""
    with _lock:
        latest = {job.key: job for job in _jobs if job.world == world}  # a later try replaces the one before
    done = sorted((job for job in latest.values() if job.finished), key=lambda job: -job.finished)
    return [{"what": job.label, "kind": job.kind, "piece": job.piece, "unit": job.unit,
             "minutes_ago": int((time.time() - job.finished) / 60), "error": job.error} for job in done]
