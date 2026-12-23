"""Images and videos as the assistant and the MCP app can take them: small JPEGs, a contact sheet per video, and files in pieces.

A tool result holds about 150,000 characters, so nothing here returns more than :data:`MAX_BYTES` at once.
"""

from __future__ import annotations

import base64
from io import BytesIO
from pathlib import Path
from typing import Dict, List

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, Response
from PIL import Image, ImageDraw

from app.assets.worlds import IMAGE_SUFFIXES
from app.connector.access import link_is_valid
from app.settings import resolve

#: Raw bytes per tool result; base64 makes them a third longer.
MAX_BYTES = 96_000
THUMBNAIL_SIDE = 640
#: The app shrinks an upload to this before sending it, so it fits in a tool call.
REFERENCE_SIDE = 1024

#: A contact sheet: frames spread over the whole clip, each with its time.
SHEET_COLUMNS, SHEET_ROWS, SHEET_FRAME_WIDTH = 4, 3, 400

router = APIRouter()


def media_file(path: str) -> Path:
    """The image or video at a data-relative ``path``. Raises ``ValueError`` for anything else."""
    file = resolve(path)
    if file.suffix.lower() not in IMAGE_SUFFIXES | {".mp4"} or not file.is_file():
        raise ValueError(f"no image or video at {path!r}")
    return file


def video_frames(path: Path, count: int) -> List[Image.Image]:
    """``count`` frames spread evenly over a video, each labelled with its time (fewer if some cannot be read)."""
    import av

    frames = []
    with av.open(str(path)) as container:
        stream = container.streams.video[0]
        length = float(container.duration or 0) / av.time_base
        for index in range(count):
            at = length * (index + 0.5) / count
            container.seek(int(at * av.time_base))  # to the key frame before it; then decode up to it
            frame = None
            for frame in container.decode(stream):
                if frame.time is None or frame.time >= at:
                    break
            if frame is None:
                continue
            image = frame.to_image()
            image.thumbnail((SHEET_FRAME_WIDTH, SHEET_FRAME_WIDTH))
            if count > 1:
                ImageDraw.Draw(image).text((8, 6), f"{at:.1f} s", fill="white", stroke_width=2, stroke_fill="black",
                                           font_size=18)
            frames.append(image)
    if not frames:
        raise ValueError(f"no frame could be read from {path.name}")
    return frames


def contact_sheet(path: Path) -> Image.Image:
    """One image that shows a whole video: its frames in reading order."""
    frames = video_frames(path, SHEET_COLUMNS * SHEET_ROWS)
    width, height = frames[0].size
    sheet = Image.new("RGB", (width * SHEET_COLUMNS, height * SHEET_ROWS))
    for index, frame in enumerate(frames):
        sheet.paste(frame, (index % SHEET_COLUMNS * width, index // SHEET_COLUMNS * height))
    return sheet


def jpeg(image: Image.Image, side: int, limit: int = MAX_BYTES) -> bytes:
    """``image`` as a JPEG at most ``side`` pixels long and ``limit`` bytes big, shrunk until it fits."""
    image = image.convert("RGB")
    while True:
        image.thumbnail((side, side))
        buffer = BytesIO()
        image.save(buffer, "JPEG", quality=80)
        if buffer.tell() <= limit or side <= 64:
            return buffer.getvalue()
        side = int(max(image.size) * 0.8)


def thumbnail(path: Path) -> bytes:
    """A small JPEG of an image, or of a video's middle frame."""
    if path.suffix.lower() == ".mp4":
        return jpeg(video_frames(path, 1)[0], THUMBNAIL_SIDE)
    with Image.open(path) as image:
        return jpeg(image, THUMBNAIL_SIDE)


def for_model(path: Path, limit: int) -> bytes:
    """What the assistant looks at: the image, or the video's contact sheet."""
    if path.suffix.lower() == ".mp4":
        return jpeg(contact_sheet(path), SHEET_COLUMNS * SHEET_FRAME_WIDTH, limit)
    with Image.open(path) as image:
        return jpeg(image, 1536, limit)


def piece_of_file(path: Path, offset: int) -> Dict:
    """Up to :data:`MAX_BYTES` of a file from ``offset``, in base64, with the ``next`` offset (``None`` at the end)."""
    size = path.stat().st_size
    with path.open("rb") as handle:
        handle.seek(offset)
        data = handle.read(MAX_BYTES)
    end = offset + len(data)
    return {"data": base64.b64encode(data).decode(), "next": end if data and end < size else None, "size": size}


@router.get("/media/{path:path}", include_in_schema=False)
def get_media(path: str, expires: int = 0, signature: str = "", thumb: bool = False) -> Response:
    """A file by its signed link (see :mod:`access`); with ``thumb``, a small JPEG of it."""
    if not link_is_valid(path, expires, signature):
        raise HTTPException(403, "This link is not valid or has expired. Ask for a new one.")
    try:
        file = media_file(path)
        if thumb:
            return Response(thumbnail(file), media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})
        return FileResponse(file, headers={"Cache-Control": "private, max-age=86400"})
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc
