"""Images and videos, all rendered by Runware (https://runware.ai) with one key, ``RUNWARE_API_KEY``.

Assets are drawn at 2K and high quality; frames at 1K, since they only guide a video (or can be redrawn). Every render
is a new file, and Runware reports what it cost.
"""

import base64
import logging
import mimetypes
import os
import time
import uuid
from io import BytesIO
from pathlib import Path

import httpx
from PIL import Image

from app.files import save_media
from app.worlds import log_cost

#: Aspect ratio -> as the video model names it. Characters and locations are always ``panorama``.
ASPECT_RATIOS = {"landscape": "16:9", "square": "1:1", "portrait": "9:16", "panorama": "3:1"}


def _sizes(landscape: tuple, square: tuple, panorama: tuple) -> dict:
    return {"landscape": landscape, "square": square, "portrait": landscape[::-1], "panorama": panorama}


#: The GPT models and Klein take any size; the others only these, and call 21:9 their widest.
_FREE_SIZES = {"2K": _sizes((2048, 1152), (2048, 2048), (3072, 1024)),
               "1K": _sizes((1360, 768), (1024, 1024), (1776, 592))}
_GPT_SETTINGS = {"2K": {"quality": "high"}, "1K": {"quality": "medium"}}

#: ``price`` is a rough USD per image, used until the world's own log knows better.
MODELS = {
    "gpt-image-sunburst": {
        "air": "openai:gpt-image@2.6-sunburst", "max_references": 16, "price": {"2K": 0.19, "1K": 0.07},
        "label": "GPT-Image-2.6 Sunburst (detailed, precise; ~$0.04-0.19/image)",
        "sizes": _FREE_SIZES, "settings": _GPT_SETTINGS},
    "gpt-image-flare": {
        "air": "openai:gpt-image@2.6-flare", "max_references": 16, "price": {"2K": 0.19, "1K": 0.17},
        "label": "GPT-Image-2.6 Flare (fast iteration; ~$0.06-0.19/image)",
        "sizes": _FREE_SIZES, "settings": _GPT_SETTINGS},
    "nano-banana": {
        "air": "google:nano-banana@2.1", "max_references": 14, "price": {"2K": 0.05, "1K": 0.034},
        "label": "Nano Banana 2.1 (~$0.03-0.05/image)",
        "sizes": {"2K": _sizes((2752, 1536), (2048, 2048), (3168, 1344)),
                  "1K": _sizes((1376, 768), (1024, 1024), (1584, 672))},
        "settings": {"2K": {"thinkingLevel": "high"}, "1K": {"thinkingLevel": "high"}}},
    "nano-banana-3": {
        "air": "google:gemini-nano-banana@3", "max_references": 14, "price": {"2K": 0.08, "1K": 0.07},
        "label": "Nano Banana 3 (~$0.07-0.08/image)",
        "sizes": {"2K": _sizes((2720, 1530), (2048, 2048), (3061, 1312)),
                  "1K": _sizes((1344, 756), (1024, 1024), (1493, 640))},
        "settings": {"2K": {"thinkingLevel": "high"}, "1K": {"thinkingLevel": "high"}}},
    "flux-3": {
        "air": "bfl:flux@3-image", "max_references": 10, "price": {"2K": 0.10, "1K": 0.048},
        "label": "FLUX 3 Image (~$0.05-0.10/image)",
        "sizes": {"2K": _sizes((2736, 1536), (2048, 2048), (3136, 1344)),
                  "1K": _sizes((1360, 768), (1024, 1024), (1568, 672))}},
    "flux-3-klein": {
        "air": "bfl:flux@3-image-klein", "max_references": 4, "price": {"2K": 0.02, "1K": 0.004},
        "label": "FLUX 3 Image Klein (cheapest and fast, ~$0.003-0.02/image)", "sizes": _FREE_SIZES},
}
DEFAULT_MODEL = "nano-banana"
#: Uploaded references per asset: what every model takes.
MAX_UPLOADS = min(model["max_references"] for model in MODELS.values())

#: MAGI-2 cuts between shots and takes reference images, but no first frame together with them.
VIDEO = {
    "name": "MAGI-2", "air": "sandai:magi@2", "resolution": "1080p", "usd_per_second": 0.08,
    "min_seconds": 4, "max_seconds": 30, "default_seconds": 10, "max_references": 10,
    "sizes": _sizes((1920, 1080), (1440, 1440), (2206, 946)),
}
#: How long to wait for a result: a 30 s clip can take well over ten minutes. Runware says "processing" even of a task
#: that never reached it, so this is also when a lost one fails.
IMAGE_TIMEOUT, VIDEO_TIMEOUT, POLL = 600, 1500, 5
#: Runware's codes for a task it turned away before it ran, and the seconds to wait before each new try.
REFUSED = {"serviceOverloaded", "providerRateLimitExceeded", "inferenceRateLimitExceeded"}
RETRY_WAITS = (3, 10, 30)


def _send(task: dict) -> dict:
    """Send one Runware task and return its result: empty, or without its file, while it is still on its way.

    A task that was refused before it ran is sent again. One that may have run never is, because it would be paid for
    twice: when the connection drops, the caller asks for its result by its id.
    """
    key = os.environ.get("RUNWARE_API_KEY")
    if not key:
        raise RuntimeError("RUNWARE_API_KEY is not set (see backend/.env)")
    asking = task["taskType"] == "getResponse"  # about a task already sent: trouble here says nothing about it
    for wait in (*RETRY_WAITS, None):
        try:
            response = httpx.post("https://api.runware.ai/v1", json=[task], headers={"Authorization": f"Bearer {key}"},
                                  timeout=300)
        except (httpx.ConnectError, httpx.ConnectTimeout) as error:  # it never arrived
            if asking:
                return {}
            if wait is None:
                raise RuntimeError("Runware could not be reached. Nothing was rendered.") from error
            time.sleep(wait)
            continue
        except httpx.TransportError:
            return {}
        try:
            body = response.json()
        except ValueError:
            body = {}
        errors = body.get("errors") or []
        refused = errors[0].get("code") in REFUSED if errors else response.status_code in (429, 503)
        if refused and wait is not None:
            time.sleep(min(errors[0].get("retryAfter") or wait if errors else wait, 60))
            continue
        if asking and (refused or not errors and response.status_code >= 500):
            return {}
        if errors:
            raise RuntimeError("; ".join(map(_reason, errors)))
        if response.status_code in (502, 504):  # lost on the way back
            return {}
        if response.is_error:
            raise RuntimeError(f"Runware answered with an error (HTTP {response.status_code}).")
        result = next(iter(body.get("data") or []), {})
        if result.get("status") == "error":
            raise RuntimeError(_reason(result))
        return result
    raise AssertionError("the last try returns or raises")


def _reason(error: dict) -> str:
    """Why a render failed, with what Runware's support and its dashboard find it by."""
    found_by = ", ".join(filter(None, [error.get("code"), error.get("taskUUID") and f"task {error['taskUUID']}"]))
    return (error.get("message") or "Runware reported that the render failed") + (f" ({found_by})" if found_by else "")


def _render(task: dict, timeout: int, *files: str) -> dict:
    """Run a task until its result has one of ``files``. An image that takes over two minutes is asked for again
    like a video, and so is anything whose connection dropped."""
    result = _send(task)
    deadline = time.monotonic() + timeout
    while not any(result.get(file) for file in files):
        if time.monotonic() > deadline:
            raise RuntimeError(f"Not ready after {timeout // 60} minutes (task {task['taskUUID']}).")
        time.sleep(POLL)
        result = _send({"taskType": "getResponse", "taskUUID": task["taskUUID"]})
    return result


def _download(url: str) -> bytes:
    """A finished file. It is paid for, so a dropped connection is not the end of it."""
    for wait in (*RETRY_WAITS, None):
        try:
            return httpx.get(url, timeout=120, follow_redirects=True).raise_for_status().content
        except httpx.HTTPError as error:
            if wait is None:
                raise RuntimeError(f"It rendered, but could not be downloaded: {url}") from error
            time.sleep(wait)


def _task(kind: str, model: str, prompt: str, size: tuple, references: list[str]) -> dict:
    return {"taskType": kind, "taskUUID": str(uuid.uuid4()), "model": model, "positivePrompt": prompt,
            "width": size[0], "height": size[1], "numberResults": 1, "includeCost": True,
            **({"inputs": {"referenceImages": references}} if references else {})}


def _data_uri(data: bytes, mime: str = "image/jpeg") -> str:
    return f"data:{mime};base64,{base64.b64encode(data).decode()}"


def _bill(world: str, kind: str, label: str, provider: str, result: dict, estimate: float) -> None:
    """Log what a render cost, before anything else can go wrong with it. It is paid for: failing to write that down
    must not lose it."""
    billed = result.get("cost")
    try:
        log_cost(world, kind, label, provider, estimate if billed is None else billed, estimated=billed is None)
    except Exception as error:
        logging.getLogger("uvicorn.error").warning("Cost not logged: %s in %s, %s: %s", label, world, billed, error)


def draw(world: str, kind: str, label: str, prompt: str, folder: Path, model: str, references: list[Path],
         aspect_ratio: str, resolution: str) -> Path:
    """Render one image into ``folder`` and log what it cost."""
    chosen = MODELS[model]
    images = [_data_uri(file.read_bytes(), mimetypes.guess_type(file.name)[0] or "image/png")
              for file in references[:chosen["max_references"]]]
    task = _task("imageInference", chosen["air"], prompt, chosen["sizes"][resolution][aspect_ratio], images)
    task |= {"outputType": "base64Data", "outputFormat": "JPG", "outputQuality": 95, "deliveryMethod": "sync"}
    if "settings" in chosen:
        task["settings"] = chosen["settings"][resolution]
    result = _render(task, IMAGE_TIMEOUT, "imageBase64Data", "imageURL")
    _bill(world, kind, label, model, result, chosen["price"][resolution])
    data = result.get("imageBase64Data")
    return save_media(folder, f"{label}.jpg", base64.b64decode(data) if data else _download(result["imageURL"]))


def film(world: str, label: str, prompt: str, folder: Path, references: list[Path], aspect_ratio: str,
         seconds: int) -> Path:
    """Render one video into ``folder`` and log what it cost. Takes minutes."""
    images = []
    for reference in references:
        image, buffer = Image.open(reference).convert("RGB"), BytesIO()
        image.thumbnail((2048, 2048))
        image.save(buffer, "JPEG", quality=92)
        images.append(_data_uri(buffer.getvalue()))
    task = _task("videoInference", VIDEO["air"], prompt, VIDEO["sizes"][aspect_ratio], images)
    task |= {"duration": seconds, "outputType": "URL", "outputFormat": "MP4", "deliveryMethod": "async"}
    result = _render(task, VIDEO_TIMEOUT, "videoURL")
    _bill(world, "video", label, "runware", result, seconds * VIDEO["usd_per_second"])
    return save_media(folder, f"{label}.mp4", _download(result["videoURL"]))
