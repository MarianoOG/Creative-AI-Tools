"""Showing images and videos: signed links, thumbnails, and a contact sheet of a video.

An ``<img>`` or ``<video>`` cannot send the API key, so a link carries its own signature: it opens one file, for a day.
A tool result holds about 150,000 characters, so nothing here returns more than :data:`MAX_BYTES` at once.
"""

import base64
import hashlib
import hmac
import os
import time
from io import BytesIO
from pathlib import Path
from urllib.parse import quote

import av
from PIL import Image, ImageDraw, ImageOps

from app.files import relative

API_KEY = os.environ.get("MCP_API_KEY", "").strip()
#: Where the backend is reached from outside (``https://...run.app``). Without it there are no links.
PUBLIC_URL = os.environ.get("PUBLIC_URL", "").strip().rstrip("/")

MAX_BYTES = 96_000
#: A contact sheet: frames spread over the whole video, each with its time.
COLUMNS, ROWS, FRAME_WIDTH = 4, 3, 400


def _signature(path: str, expires: int) -> str:
    return hmac.new(API_KEY.encode(), f"{path}\n{expires}".encode(), hashlib.sha256).hexdigest()


def link_is_valid(path: str, expires: int, signature: str) -> bool:
    return bool(API_KEY) and time.time() < expires and hmac.compare_digest(
        signature.encode(), _signature(path, expires).encode())


def shown(file: Path | None) -> dict | None:
    """How the pages open a file: its ``path``, and links to it (``url``, ``thumb``) when the backend is online."""
    if not file:
        return None
    path, url = relative(file), None
    if API_KEY and PUBLIC_URL:
        # Rounded to the hour, so a page that refreshes keeps the same links and the browser its cache.
        expires = int(time.time()) // 3600 * 3600 + 24 * 3600
        url = f"{PUBLIC_URL}/media/{quote(path)}?expires={expires}&signature={_signature(path, expires)}"
    return {"path": path, "url": url, "thumb": url and f"{url}&thumb=true"}


def jpeg(image: Image.Image, side: int, limit: int = MAX_BYTES) -> bytes:
    """``image`` at most ``side`` pixels long, shrunk until it takes at most ``limit`` bytes. Upright, as its camera
    says, and on white where it is transparent: a JPEG keeps neither."""
    image = ImageOps.exif_transpose(image)
    if image.has_transparency_data:
        image = image.convert("RGBA")
        image = Image.alpha_composite(Image.new("RGBA", image.size, "white"), image)
    image = image.convert("RGB")
    while True:
        image.thumbnail((side, side))
        buffer = BytesIO()
        image.save(buffer, "JPEG", quality=80)
        if buffer.tell() <= limit or side <= 64:
            return buffer.getvalue()
        side = int(max(image.size) * 0.8)


def _video_frames(file: Path, count: int) -> list[Image.Image]:
    frames = []
    with av.open(str(file)) as video:
        length = float(video.duration or 0) / av.time_base
        for index in range(count):
            at = length * (index + 0.5) / count
            video.seek(int(at * av.time_base))  # to the key frame before it; then decode up to it
            frame = None
            for frame in video.decode(video=0):
                if frame.time is None or frame.time >= at:
                    break
            if frame:
                image = frame.to_image()
                image.thumbnail((FRAME_WIDTH, FRAME_WIDTH))
                if count > 1:
                    ImageDraw.Draw(image).text((8, 6), f"{at:.1f} s", fill="white", stroke_width=2,
                                               stroke_fill="black", font_size=18)
                frames.append(image)
    if not frames:
        raise ValueError(f"no frame could be read from {file.name}")
    return frames


def _contact_sheet(file: Path) -> Image.Image:
    frames = _video_frames(file, COLUMNS * ROWS)
    width, height = frames[0].size
    sheet = Image.new("RGB", (width * COLUMNS, height * ROWS))
    for index, frame in enumerate(frames):
        sheet.paste(frame, (index % COLUMNS * width, index // COLUMNS * height))
    return sheet


def picture(file: Path, side: int = 640, limit: int = MAX_BYTES, sheet: bool = False) -> bytes:
    """A small JPEG of an image, or of a video: its middle frame, or all of it as a contact ``sheet``."""
    if file.suffix.lower() == ".mp4":
        return jpeg(_contact_sheet(file) if sheet else _video_frames(file, 1)[0], side, limit)
    with Image.open(file) as image:
        return jpeg(image, side, limit)


def part_of(file: Path, offset: int) -> dict:
    """Up to :data:`MAX_BYTES` of a file from ``offset``, and where the ``next`` part starts (``None`` at the end)."""
    with file.open("rb") as handle:
        handle.seek(offset)
        data = handle.read(MAX_BYTES)
    end, size = offset + len(data), file.stat().st_size
    return {"data": base64.b64encode(data).decode(), "next": end if end < size else None, "size": size}
