"""Shot videos with Runware (Sand AI MAGI-2, MiniMax H3 Fast or Gemini Omni Flash 1.2): a shot's final frame, animated.

A video starts from the shot's final frame (its first frame) and is prompted
with the shot's text (the scene's heading and summary, the shot's action and
its tagged cast) and the world's style. The camera moves only as the action
says; a shot that says nothing about it keeps the camera still. MAGI-2 renders at 1080p, in the size it
lists for the episode's aspect ratio; H3 Fast at 768p, the highest resolution it offers; Omni Flash at 720p.
None has dialogue or voices (MAGI-2 and Omni Flash make sound natively, so the prompt asks for ambient
sound only). The file is saved in the scene folder as
``{uuid8}-{shot}-video.mp4``; every render gets a new uuid, so nothing is overwritten.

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
from typing import Any, Dict, Optional, Tuple

from PIL import Image

from app.assets import costs
from app.assets.generation import RUNWARE_URL, _api_key

#: Model key -> how it is called and shown. ``usd_per_second`` is Runware's list price at that
#: resolution, only used for the price shown before a render and when Runware reports no cost;
#: the logged figure is the billed one. ``durations`` are the clip lengths it renders from a frame.
VIDEO_MODELS: Dict[str, Dict[str, Any]] = {
    "magi-2": {
        "air": "sandai:magi@2", "name": "MAGI-2", "resolution": "1080p",
        "usd_per_second": 0.08,  # checked 2026-12-07
        "durations": tuple(range(4, 31)),
        # It takes a width and height (from this list) instead of a resolution. Its widest is ~21:9.
        "sizes": {"16:9": (1920, 1080), "1:1": (1440, 1440), "9:16": (1080, 1920), "3:1": (2206, 946)},
    },
    "minimax-h3-fast": {
        "air": "minimax:h3@fast", "name": "MiniMax H3 Fast", "resolution": "768p",
        "usd_per_second": 0.08,  # checked 2026-11-08
        "durations": (5, 6, 8, 10, 15),
    },
    "gemini-omni-flash-1.2": {
        "air": "google:gemini@omni-flash-1.2", "name": "Gemini Omni Flash 1.2", "resolution": "720p",
        "usd_per_second": 0.07,  # checked 2026-11-27; 3 to 15 s, but at most 10 s from a frame
        "durations": (5, 6, 8, 10),
    },
}
DEFAULT_VIDEO_MODEL = "magi-2"
#: Lengths a shot can have in the script: any whole second up to the longest clip any model renders. A model
#: renders the shortest length it has that fits (:func:`render_seconds`); the editor trims the clip to the shot.
DURATIONS = tuple(range(1, max(max(model["durations"]) for model in VIDEO_MODELS.values()) + 1))
DEFAULT_DURATION = 5


def render_seconds(duration: int, model: str) -> Optional[int]:
    """How long a clip ``model`` renders for a shot of ``duration`` seconds: the shortest length it has that is at
    least that long. ``None`` when the shot is longer than any it has."""
    return next((seconds for seconds in VIDEO_MODELS[model]["durations"] if seconds >= duration), None)

#: The frame is sent at about the output size: a 2K still would only add upload time. Models
#: with ``sizes`` get it fitted to the video's size instead.
_FRAME_MAX_SIDE = 1366
#: How long to wait for one video, and how often to ask. A 30 s MAGI-2 clip can take well over ten minutes.
_TIMEOUT_SECONDS = 1500
_POLL_SECONDS = 5

#: Comes after the shot and the style, so it has the last word on what moves and what is heard.
VIDEO_DIRECTION = (
    "Animate the attached image as the first frame of this shot. It is fact, not inspiration: keep its "
    "characters, their designs and costumes, the location, the composition and the art style exactly, and "
    "keep that style consistent in every frame. Move only what the shot describes, with natural, readable "
    "motion, and move the camera only as the shot describes; if it says nothing about the camera, keep it "
    "static. Do not cut to another shot. "
    "Sound: no dialogue, no voices, no narration, no singing and no lip-sync; ambient sound and effects only."
)


def build_video_prompt(description: str, style: str) -> str:
    """The prompt for one shot video: what happens (camera included), the world's style, then how to animate the frame."""
    if not style.strip():
        raise ValueError("this world has no style yet - write one in World settings (the gear beside the world picker)")
    if not description.strip():
        raise ValueError("description must not be empty")
    return "\n\n".join([description.strip(), f"Style: {style.strip()}", VIDEO_DIRECTION])


def price(duration: int, model: str = DEFAULT_VIDEO_MODEL) -> float:
    """The list price of one clip of ``duration`` seconds with ``model``."""
    return round(VIDEO_MODELS[model]["usd_per_second"] * duration, 4)


def _frame_data_uri(frame: Path, box: Tuple[int, int] = (_FRAME_MAX_SIDE, _FRAME_MAX_SIDE)) -> str:
    """The final frame as a JPEG data URI, scaled down to fit in ``box``."""
    image = Image.open(frame).convert("RGB")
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


def _runware_video(prompt: str, frame: Path, duration: int, model: str,
                   end_frame: Optional[Path] = None, ratio: str = "16:9") -> Tuple[bytes, Optional[float]]:
    import httpx

    size = VIDEO_MODELS[model].get("sizes", {}).get(ratio)
    box = size or (_FRAME_MAX_SIDE, _FRAME_MAX_SIDE)
    frames = [{"image": _frame_data_uri(frame, box), "frame": "first"}]
    if end_frame:
        frames.append({"image": _frame_data_uri(end_frame, box), "frame": "last"})
    task_uuid = str(uuid.uuid4())
    task: Dict[str, Any] = {
        "taskType": "videoInference",
        "taskUUID": task_uuid,
        "model": VIDEO_MODELS[model]["air"],
        "positivePrompt": prompt,
        "duration": duration,
        "inputs": {"frameImages": frames},
        "outputType": "URL",
        "outputFormat": "MP4",
        "numberResults": 1,
        "deliveryMethod": "async",
        # Reports the exact USD this task billed, on the video result.
        "includeCost": True,
    }
    if size:
        task["width"], task["height"] = size
    else:
        task["resolution"] = VIDEO_MODELS[model]["resolution"]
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


def generate_video(world: str, label: str, description: str, style: str, frame: Path, directory: Path,
                   duration: int = DEFAULT_DURATION, end_frame: Optional[Path] = None,
                   model: str = DEFAULT_VIDEO_MODEL, ratio: str = "16:9") -> Path:
    """Render one shot video from its final ``frame`` and save it as ``{uuid8}-{label}.mp4`` in ``directory``.

    With ``end_frame`` (the next shot's final frame) the clip ends on it. ``ratio`` is the episode's
    (``"16:9"``, ...): models that take a size render the one they list for it.

    Raises if Runware fails; nothing is written then. What it billed is appended to ``world``'s cost log.
    """
    if model not in VIDEO_MODELS:
        raise ValueError(f"the video model must be one of {list(VIDEO_MODELS)}")
    if duration not in VIDEO_MODELS[model]["durations"]:
        raise ValueError(f"{VIDEO_MODELS[model]['name']} renders clips of "
                         f"{', '.join(map(str, VIDEO_MODELS[model]['durations']))} seconds, not {duration}")
    prompt = build_video_prompt(description, style)
    data, cost = _runware_video(prompt, frame, duration, model, end_frame, ratio)
    path = directory / f"{uuid.uuid4().hex[:8]}-{label}.mp4"
    directory.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    try:
        usd, estimated = (cost, False) if cost is not None else (price(duration, model), True)
        costs.record(world, "video", label, "runware", usd, estimated)
    except Exception:
        pass  # a logging bug must never cost an already-paid-for render.
    return path
