"""Insert cards: the stand-in image of a motion graphics or footage shot. Drawn locally, no provider, no cost.

An insert is never generated: it is made or filmed elsewhere and dropped into
the edit. Until then its place in the timeline holds a card: white text on
black, at the size of the episode's frames, saying which shot it is, what kind,
how long, and what it should show. Nothing here reads or writes anything but
the one image.
"""

from __future__ import annotations

import textwrap
from pathlib import Path
from typing import List, Tuple

from PIL import Image, ImageDraw, ImageFont

WHITE, GREY = (255, 255, 255), (170, 170, 170)


def _font(size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.load_default(size=size)


def _wrap(text: str, font: ImageFont.FreeTypeFont, width: int) -> List[str]:
    """``text`` in lines no wider than ``width`` pixels (paragraphs kept)."""
    average = max(1, font.getlength("abcdefghijklmnopqrstuvwxyz") / 26)
    columns = max(10, int(width / average))
    lines: List[str] = []
    for paragraph in text.split("\n"):
        lines += textwrap.wrap(paragraph, columns) or [""]
    return lines


def render(path: Path, size: Tuple[int, int], label: str, kind: str, heading: str, text: str, seconds: int) -> Path:
    """Draw the card for one insert into ``path`` (PNG): ``label`` (``1.2``) and ``kind`` large at the top, the
    scene's ``heading`` and the length under them, then the shot's ``text``, shrunk until it fits."""
    width, height = size
    unit = min(width, height)
    margin = int(unit * 0.08)
    image = Image.new("RGB", size, (0, 0, 0))
    draw = ImageDraw.Draw(image)
    title = _font(int(unit * 0.11))
    small = _font(int(unit * 0.04))
    y = margin
    draw.text((margin, y), f"{label}  {kind.upper()}", font=title, fill=WHITE)
    y += int(unit * 0.14)
    draw.text((margin, y), f"{heading}  ·  {seconds} s", font=small, fill=GREY)
    y += int(unit * 0.08)
    room = height - margin - y
    for scale in (0.055, 0.045, 0.037, 0.03, 0.025, 0.02):
        body = _font(max(10, int(unit * scale)))
        lines = _wrap(text, body, width - 2 * margin)
        step = int(body.size * 1.35)
        if len(lines) * step <= room:
            break
    lines = lines[: max(1, room // step)]
    for line in lines:
        draw.text((margin, y), line, font=body, fill=WHITE)
        y += step
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path, "PNG")
    return path
