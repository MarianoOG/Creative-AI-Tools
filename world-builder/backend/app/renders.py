"""Rendering: what an asset, a frame or a clip is made from, and the queue that renders them in the background.

A clip takes longer than a request can, so every render is a job. Jobs live in memory only: what is finished is in the
world's files, and a restart loses nothing else.
"""

import logging
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Callable, Literal

from pydantic import BaseModel, Field

from app import pieces, prompts, runware, worlds
from app.files import DATA_DIR
from app.worlds import KINDS, Kind


# --- the queue -------------------------------------------------------------------------------

@dataclass
class Job:
    world: str
    what: str  # as people read it
    kind: Literal["asset", "frame", "clip"]
    unit: str  # the asset's name, or the shot's or clip's id
    price: float
    run: Callable[[], None]
    piece: str | None = None
    detail: str = ""  # an asset's kind and variation
    after: "Job | None" = None  # drawn from what this one renders
    error: str | None = None
    started: float | None = None
    finished: float | None = None
    future: Future = field(default_factory=Future)

    @property
    def key(self) -> tuple:
        return self.kind, self.piece, self.unit, self.detail

    def work(self) -> None:
        try:
            if self.after:
                self.after.future.result()
                if self.after.error:
                    raise RuntimeError("not rendered, because the image it is drawn from failed")
            self.started = time.time()
            self.run()
        except Exception as error:
            self.error = str(error) or type(error).__name__
            logging.getLogger("uvicorn.error").warning("Render failed: %s in %s: %s", self.what, self.world, self.error)
        finally:
            self.finished = time.time()

    def view(self, **state) -> dict:
        return {"what": self.what, "kind": self.kind, "piece": self.piece, "unit": self.unit,
                "detail": self.detail, **state}


#: How many render at once. The providers' rate limits are the ceiling.
_pool = ThreadPoolExecutor(8, thread_name_prefix="render")
_jobs: list[Job] = []
_lock = threading.Lock()


def start(jobs: list[Job]) -> None:
    """Start every job, or none if one of them is already on its way."""
    with _lock:
        running = {(job.world, job.key) for job in _jobs if not job.finished}
        for job in jobs:
            if (job.world, job.key) in running:
                raise ValueError(f"{job.what} is already rendering. Nothing was started.")
        _jobs[:] = [job for job in _jobs if not job.finished] + [job for job in _jobs if job.finished][-100:]
        for job in jobs:
            job.future = _pool.submit(job.work)
        _jobs.extend(jobs)


def rendering(world: str) -> list[dict]:
    """What is on its way in a world: with the ``seconds`` since it started, or ``None`` while it waits its turn."""
    with _lock:
        jobs = [job for job in _jobs if job.world == world and not job.finished]
    return [job.view(seconds=int(time.time() - job.started) if job.started else None) for job in jobs]


def last_renders(world: str) -> list[dict]:
    """How the last render of each thing ended, newest first, with its ``error`` if it failed."""
    with _lock:
        latest = {job.key: job for job in _jobs if job.world == world and job.finished}
    return [job.view(minutes_ago=int((time.time() - job.finished) / 60), error=job.error, finished=job.finished)
            for job in sorted(latest.values(), key=lambda job: -job.finished)]


# --- what to render ---------------------------------------------------------------------------

class Target(BaseModel):
    kind: Literal["asset", "frame", "clip"]
    id: str = Field(description="The asset's name, or the id of the shot (frame) or clip from view_piece.")
    asset_type: Kind | None = Field(None, description="For an asset.")
    variation: str | None = Field(None, description="For an asset: one of its variations (`older`, `night`). Leave out "
                                  "for its preferred image.")


def price(world: str, model: str, resolution: str) -> float:
    """What one image costs: this world's average so far (``2K`` assets, ``1K`` frames), else a rough list price."""
    logged = [entry["usd"] for entry in worlds.read_costs(world) if entry["provider"] == model
              and (entry["asset_type"] == "final") == (resolution == "1K")]
    return round(sum(logged) / len(logged), 3) if logged else runware.MODELS[model]["price"][resolution]


def plan(world: str, targets: list[Target], piece: str | None, model: str | None) -> list[Job]:
    """A job for each target. Raises when one of them cannot be rendered yet."""
    if not (style := worlds.read_world(world)["style"]):
        raise ValueError("This world has no style yet: write one in World settings.")
    jobs = {}
    for target in targets:
        if target.kind == "asset":
            job = _asset_job(world, target, model or runware.DEFAULT_MODEL, style)
        elif not piece:
            raise ValueError("Give the piece of these frames and clips.")
        else:
            job = (_frame_job if target.kind == "frame" else _clip_job)(world, piece, target.id, style, model)
        jobs.setdefault(job.key, job)
    for job in jobs.values():
        if job.kind == "asset":
            _wait_for_base(world, job, jobs)
    return sorted(jobs.values(), key=_waits_for)  # what others wait for goes first


def _wait_for_base(world: str, job: Job, jobs: dict[tuple, Job]) -> None:
    """Draw a variation after the one it is based on, when both are in ``jobs``; else that one needs an image."""
    kind, _, variation = job.detail.partition(" ")
    asset = worlds.find_asset(worlds.read_world(world), kind, job.unit)
    if based_on := worlds.find_variation(asset, variation)["based_on"]:
        job.after = jobs.get(("asset", None, job.unit, f"{kind} {based_on}"))
        if not job.after and not worlds.image_file(world, kind, worlds.find_variation(asset, based_on)):
            raise ValueError(f"{job.what} is drawn from {job.unit} ({based_on}), which has no image yet: generate that "
                             "one first, or both together.")


def _waits_for(job: Job) -> int:
    return 1 + _waits_for(job.after) if job.after else 0


def _asset_job(world: str, target: Target, model: str, style: str) -> Job:
    """One variation of an asset, from its description, its references and the image it is based on."""
    if not target.asset_type:
        raise ValueError(f"Give the asset_type of {target.id!r}.")
    kind, asset = target.asset_type, worlds.find_asset(worlds.read_world(world), target.asset_type, target.id)
    chosen = worlds.find_variation(asset, target.variation or asset["preferred"])
    name, variation, based_on = asset["name"], chosen["name"], chosen["based_on"]
    uploads = worlds.reference_files(world, chosen)
    prompt = prompts.asset_prompt(kind, chosen["description"], style, anchored=bool(based_on), references=bool(uploads))

    def run() -> None:
        now = worlds.find_asset(worlds.read_world(world), kind, name)  # its base may have been drawn just before
        design = worlds.image_file(world, kind, worlds.find_variation(now, based_on)) if based_on else None
        if based_on and not design:
            raise RuntimeError(f"the image it is drawn from, {name} ({based_on}), is gone")
        file = runware.draw(world, kind, f"{name}-{variation}", prompt, worlds.world_folder(world) / KINDS[kind], model,
                            [design, *uploads] if design else uploads, "landscape" if kind == "object" else "panorama",
                            "2K")
        worlds.save_image(world, kind, name, variation, model, file.name)

    return Job(world, f"{name} ({variation})", "asset", name, price(world, model, "2K"), run,
               detail=f"{kind} {variation}")


def _frame_job(world: str, piece: str, shot_id: str, style: str, model: str | None) -> Job:
    view = pieces.view_piece(world, piece)
    shot = pieces.find(pieces.shots_of(view), shot_id)
    scene = next(scene for scene in view["scenes"] if shot in scene["shots"])
    model, ratio = model or view["image_model"], view["aspect_ratio"]
    references, without_image = pieces.references_for([(scene, [shot])], worlds.images(world))
    if len(references) > (limit := runware.MODELS[model]["max_references"]):
        raise ValueError(f"This model takes at most {limit} reference images; shot {shot['number']} has "
                         f"{len(references)}. Pick another model or remove tags.")
    prompt = prompts.frame_prompt(scene, shot, _cast(world, scene, shot, without_image),
                                  [ref["label"] for ref in references], view["type"], style)

    def run() -> None:
        folder = pieces.piece_folder(world, piece)
        file = runware.draw(world, "final", f"{shot_id}-final", prompt, folder / "shots", model,
                            [DATA_DIR / ref["path"] for ref in references], ratio, "1K")
        pieces.save_render(world, piece, "shots", shot_id, final=f"shots/{file.name}", final_hash=shot["hash"],
                           final_ratio=ratio)

    return Job(world, f"Frame {shot['number']}", "frame", shot_id, price(world, model, "1K"), run, piece)


def _cast(world: str, scene: dict, shot: dict, without_image: list[str]) -> list[str]:
    """Who and what is in a shot, one line each. Described only when it has no image: an image already shows it."""
    data, lines = worlds.read_world(world), []
    for kind, list_ in KINDS.items():
        for tag in scene["locations"] if kind == "location" else shot[list_]:
            name, _, variation = tag.partition(":")
            line = f"{name.replace('_', ' ')} ({kind})"
            if tag in without_image and (asset := worlds.named(data[list_], name)):
                line += f": {(worlds.named(asset['variations'], variation) or worlds.preferred(asset))['description']}"
            lines.append(line)
    return lines


def _clip_job(world: str, piece: str, clip_id: str, style: str, _model: str | None) -> Job:
    view = pieces.view_piece(world, piece)
    clip, limit = pieces.find(view["clips"], clip_id), runware.VIDEO["max_references"]
    if not clip["shots"]:
        raise ValueError("This clip has no shots yet.")
    if not clip["check"]:
        raise ValueError("Check this clip first: its text changed since its last check, or it has none.")
    if len(clip["references"]) > limit:
        raise ValueError(f"A clip takes at most {limit} reference images; this one has {len(clip['references'])}. "
                         "Leave out key frames or remove tags.")
    prompt = prompts.clip_prompt(clip["silent_text"], [ref["label"] for ref in clip["references"]], style)

    def run() -> None:
        file = runware.film(world, f"{clip_id}-clip", prompt, pieces.piece_folder(world, piece) / "clips",
                            [DATA_DIR / ref["path"] for ref in clip["references"]], view["aspect_ratio"],
                            clip["seconds"])
        pieces.save_render(world, piece, "clips", clip_id, video=f"clips/{file.name}", video_hash=clip["hash"],
                           video_ratio=view["aspect_ratio"])

    return Job(world, f"Clip {clip['number']} ({clip['title']}, {clip['seconds']} s)", "clip", clip_id,
               clip["price_usd"], run, piece)
