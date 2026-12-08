"""Clip videos with Runware's Sand AI MAGI-2: one clip of a video piece, many shots, from its references.

A video piece is cut into **clips** (its deepest Fountain sections; a piece
without any is one clip). Each clip renders as one MAGI-2 video of 4 to 30
seconds, with cuts between its shots. It is sent only **reference images**
(MAGI-2 takes up to 10, and cannot mix them with a first frame): the design of
every character and object tagged on its shots, the panorama of every location
tagged on its scenes, and any key frames picked for it (shot frames made on the
Storyboard). The prompt says which image is which, then gives the clip's text
(scene headings and summaries, each shot's action; not its dialogue) and the
world's style. No dialogue or voices yet: ambient sound and effects only.

Videos take minutes, so the task is sent with async delivery and polled with
``getResponse`` until it finishes. What it billed (Runware's ``includeCost``)
is appended to the world's cost log; if Runware reports no cost, the list
price below is logged instead, marked ``estimated``.
"""

from __future__ import annotations

import base64
import time
import uuid
from io import BytesIO
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from PIL import Image

from app.assets import costs
from app.assets.generation import RUNWARE_URL, _api_key

#: Model key -> how it is called and shown. ``usd_per_second`` is Runware's list price, only used for the price
#: shown before a render and when Runware reports no cost; the logged figure is the billed one.
VIDEO_MODELS: Dict[str, Dict[str, Any]] = {
    "magi-2": {
        "air": "sandai:magi@2", "name": "MAGI-2", "resolution": "1080p",
        "usd_per_second": 0.08,  # checked 2026-12-08
        "durations": tuple(range(4, 31)),
        "max_references": 10,
        # It takes a width and height (from this list) instead of a resolution. Its widest is ~21:9.
        "sizes": {"16:9": (1920, 1080), "1:1": (1440, 1440), "9:16": (1080, 1920), "3:1": (2206, 946)},
    },
}
DEFAULT_VIDEO_MODEL = "magi-2"
#: Lengths a clip can have: any whole second its model renders.
DURATIONS = VIDEO_MODELS[DEFAULT_VIDEO_MODEL]["durations"]
DEFAULT_DURATION = 10
MAX_REFERENCES = VIDEO_MODELS[DEFAULT_VIDEO_MODEL]["max_references"]

#: References are sent at about the output size: a 2K still would only add upload time.
_REFERENCE_MAX_SIDE = 2048
#: How long to wait for one video, and how often to ask. A 30 s MAGI-2 clip can take well over ten minutes.
_TIMEOUT_SECONDS = 1500
_POLL_SECONDS = 5

#: Comes after the clip and the style, so it has the last word on what is kept and what is heard.
VIDEO_DIRECTION = (
    "Make one continuous video of the shots above, in their order, cutting from one shot to the next as the text "
    "goes. The reference images are fact, not inspiration: keep every character's, object's and place's design, "
    "costumes and colours exactly as they show them, and keep the art style consistent in every frame. A key frame "
    "shows how its shot looks; match it. Move the camera only as the text says; if it says nothing about the "
    "camera, keep it still. "
    "Sound: no dialogue, no voices, no narration, no singing and no lip-sync; ambient sound and effects only."
)


def build_video_prompt(description: str, labels: List[str], style: str) -> str:
    """The prompt for one clip: which reference image is which, what happens, the style, then how to render."""
    if not style.strip():
        raise ValueError("this world has no style yet - write one in World settings (the gear beside the world picker)")
    if not description.strip():
        raise ValueError("this clip has no text yet")
    parts = []
    if labels:
        parts.append("Reference images, in order:\n" + "\n".join(
            f"Image {number}: {label}" for number, label in enumerate(labels, start=1)))
    parts += [description.strip(), f"Style: {style.strip()}", VIDEO_DIRECTION]
    return "\n\n".join(parts)


def price(duration: int, model: str = DEFAULT_VIDEO_MODEL) -> float:
    """The list price of one clip of ``duration`` seconds with ``model``."""
    return round(VIDEO_MODELS[model]["usd_per_second"] * duration, 4)


def _image_data_uri(path: Path, box: Tuple[int, int] = (_REFERENCE_MAX_SIDE, _REFERENCE_MAX_SIDE)) -> str:
    """An image as a JPEG data URI, scaled down to fit in ``box``."""
    image = Image.open(path).convert("RGB")
    image.thumbnail(box)
    buffer = BytesIO()
    image.save(buffer, "JPEG", quality=92)
    return "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode()


def _post(tasks: list) -> Dict:
    import httpx

    response = httpx.post(
        RUNWARE_URL, json=tasks, headers={"Authorization": f"Bearer {_api_key('RUNWARE_API_KEY')}"}, timeout=120
    )
    body = response.json()
    if body.get("errors"):
        raise RuntimeError("; ".join(error.get("message", str(error)) for error in body["errors"]))
    response.raise_for_status()
    return body


def _video_result(task_uuid: str) -> Optional[Dict]:
    """The finished result of the task, ``None`` while it is still processing. Raises if it failed."""
    body = _post([{"taskType": "getResponse", "taskUUID": task_uuid}])
    for item in body.get("data", []):
        if item.get("taskUUID") not in (None, task_uuid):
            continue
        status = item.get("status")
        if status == "error":
            raise RuntimeError(item.get("message") or "Runware reported the video failed")
        if item.get("videoURL") or item.get("videoBase64Data"):
            return item
    return None


def _runware_video(prompt: str, references: List[Path], duration: int, model: str,
                   ratio: str = "16:9") -> Tuple[bytes, Optional[float]]:
    import httpx

    width, height = VIDEO_MODELS[model]["sizes"][ratio]
    task_uuid = str(uuid.uuid4())
    task: Dict[str, Any] = {
        "taskType": "videoInference",
        "taskUUID": task_uuid,
        "model": VIDEO_MODELS[model]["air"],
        "positivePrompt": prompt,
        "duration": duration,
        "width": width,
        "height": height,
        "inputs": {"referenceImages": [_image_data_uri(path) for path in references]},
        "outputType": "URL",
        "outputFormat": "MP4",
        "numberResults": 1,
        "deliveryMethod": "async",
        # Reports the exact USD this task billed, on the video result.
        "includeCost": True,
    }
    if not references:
        del task["inputs"]
    _post([task])

    deadline = time.monotonic() + _TIMEOUT_SECONDS
    result = None
    while result is None:
        if time.monotonic() > deadline:
            raise RuntimeError(f"the video was not ready after {_TIMEOUT_SECONDS // 60} minutes (task {task_uuid})")
        time.sleep(_POLL_SECONDS)
        result = _video_result(task_uuid)

    if result.get("videoBase64Data"):
        data = base64.b64decode(result["videoBase64Data"])
    else:
        download = httpx.get(result["videoURL"], timeout=120, follow_redirects=True)
        download.raise_for_status()
        data = download.content
    return data, result.get("cost")


def generate_video(world: str, label: str, description: str, labels: List[str], references: List[Path],
                   style: str, directory: Path, duration: int = DEFAULT_DURATION,
                   model: str = DEFAULT_VIDEO_MODEL, ratio: str = "16:9") -> Path:
    """Render one clip from its ``references`` (``labels`` say what each is) and save it as ``{uuid8}-{label}.mp4``
    in ``directory``. ``ratio`` is the piece's (``"16:9"``, ...).

    Raises if Runware fails; nothing is written then. What it billed is appended to ``world``'s cost log.
    """
    if model not in VIDEO_MODELS:
        raise ValueError(f"the video model must be one of {list(VIDEO_MODELS)}")
    if duration not in VIDEO_MODELS[model]["durations"]:
        raise ValueError(f"{VIDEO_MODELS[model]['name']} renders clips of {DURATIONS[0]} to {DURATIONS[-1]} seconds, "
                         f"not {duration}")
    if len(references) > VIDEO_MODELS[model]["max_references"]:
        raise ValueError(f"{VIDEO_MODELS[model]['name']} takes at most {VIDEO_MODELS[model]['max_references']} "
                         f"reference images, not {len(references)}")
    prompt = build_video_prompt(description, labels, style)
    data, cost = _runware_video(prompt, references, duration, model, ratio)
    path = directory / f"{uuid.uuid4().hex[:8]}-{label}.mp4"
    directory.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    try:
        usd, estimated = (cost, False) if cost is not None else (price(duration, model), True)
        costs.record(world, "video", label, "runware", usd, estimated)
    except Exception:
        pass  # a logging bug must never cost an already-paid-for render.
    return path
