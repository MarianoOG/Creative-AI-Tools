"""Images and videos, all rendered by Runware (https://runware.ai) with one key, ``RUNWARE_API_KEY``.

Assets are drawn at 2K and high quality; frames at 1K, since they only guide a video (or can be redrawn). Every render
is a new file, and Runware reports what it cost.
"""

import base64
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
        "air": "google:gemini-nano-banana@3", "max_references": 14, "price": {"2K": 0.093, "1K": 0.075},
        "label": "Nano Banana 3 (~$0.08-0.09/image)",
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
#: A 30 s clip can take well over ten minutes.
VIDEO_TIMEOUT, VIDEO_POLL = 1500, 5


def _send(task: dict) -> dict:
    """Run one Runware task and return its result (empty while a video is still rendering)."""
    key = os.environ.get("RUNWARE_API_KEY")
    if not key:
        raise RuntimeError("RUNWARE_API_KEY is not set (see backend/.env)")
    response = httpx.post("https://api.runware.ai/v1", json=[task], headers={"Authorization": f"Bearer {key}"},
                          timeout=300)
    body = response.json()
    if body.get("errors"):
        raise RuntimeError("; ".join(error.get("message", str(error)) for error in body["errors"]))
    response.raise_for_status()
    result = next(iter(body.get("data", [])), {})
    if result.get("status") == "error":
        raise RuntimeError(result.get("message") or "Runware reported that the render failed")
    return result


def _task(kind: str, model: str, prompt: str, size: tuple, references: list[str]) -> dict:
    return {"taskType": kind, "taskUUID": str(uuid.uuid4()), "model": model, "positivePrompt": prompt,
            "width": size[0], "height": size[1], "numberResults": 1, "includeCost": True,
            **({"inputs": {"referenceImages": references}} if references else {})}


def _data_uri(data: bytes, mime: str = "image/jpeg") -> str:
    return f"data:{mime};base64,{base64.b64encode(data).decode()}"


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
    result = _send(task)
    if not result.get("imageBase64Data"):
        raise RuntimeError("Runware returned no image")
    file = save_media(folder, f"{label}.jpg", base64.b64decode(result["imageBase64Data"]))
    if result.get("cost") is not None:
        log_cost(world, kind, label, model, result["cost"])
    return file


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
    result = _send(task)
    deadline = time.monotonic() + VIDEO_TIMEOUT
    while not result.get("videoURL"):
        if time.monotonic() > deadline:
            raise RuntimeError(f"The video was not ready after {VIDEO_TIMEOUT // 60} minutes "
                               f"(task {task['taskUUID']}).")
        time.sleep(VIDEO_POLL)
        result = _send({"taskType": "getResponse", "taskUUID": task["taskUUID"]})
    download = httpx.get(result["videoURL"], timeout=120, follow_redirects=True).raise_for_status()
    file = save_media(folder, f"{label}.mp4", download.content)
    billed = result.get("cost")
    log_cost(world, "video", label, "runware", seconds * VIDEO["usd_per_second"] if billed is None else billed,
             estimated=billed is None)
    return file
