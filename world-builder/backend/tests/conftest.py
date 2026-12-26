"""Every test writes into a throwaway data folder, and no test reaches a provider: Runware, Jev and Gemini are faked."""

import base64
import os
import sys
import tempfile
import time
import uuid
from io import BytesIO
from pathlib import Path

os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="world-builder-tests-")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest  # noqa: E402
from PIL import Image  # noqa: E402

from app import actions, checks, renders, runware  # noqa: E402

SCRIPT = """INT. KITCHEN - DAY

Mara walks in, wide shot. Still camera.

MARA
Hello?

Close on the lantern.
"""


def jpeg(width: int = 64, height: int = 36) -> bytes:
    buffer = BytesIO()
    Image.new("RGB", (width, height), "grey").save(buffer, "JPEG")
    return buffer.getvalue()


@pytest.fixture(autouse=True)
def sent(monkeypatch):
    """Every task "sent" to Runware."""
    tasks = []

    def send(task):
        tasks.append(task)
        if task["taskType"] == "videoInference":
            return {"videoURL": "https://example.com/clip.mp4"}
        return {"imageBase64Data": base64.b64encode(jpeg(task["width"] // 16, task["height"] // 16)).decode(),
                "cost": 0.05}

    class Video:
        content = b"mp4"

        def raise_for_status(self):
            return self

    monkeypatch.setattr(runware, "_send", send)
    monkeypatch.setattr(runware.httpx, "get", lambda *args, **kwargs: Video())
    return tasks


@pytest.fixture(autouse=True)
def jev(monkeypatch):
    """Jev finds the kitchen, Mara and the lantern where the text names them, and misses only a camera. Set
    ``jev["error"]`` to make it fail."""
    state = {"error": None, "asked": []}

    def ask(about, questions):
        if state["error"]:
            raise RuntimeError(state["error"])
        state["asked"].append(questions)
        answers = {}
        for name, question in questions.items():
            if name == "location":
                answers[name] = "kitchen"
            elif question["type"] == "choice":
                answers[name] = "older" if "older" in about["shot"] else "-"
            elif "shot" in about:
                answers[name] = float(name.split(" ")[1] in about["shot"].lower())
            else:
                answers[name] = 0.0 if name.startswith("Camera") else 1.0
        return answers

    monkeypatch.setattr(checks, "ask_jev", ask)
    monkeypatch.setattr(checks, "ask_gemini", lambda *args: {
        "missing_assets": [{"type": "object", "name": "kettle", "description": "A kettle."}], "build_elsewhere": []})
    return state


@pytest.fixture
def world():
    """A world with a style, and ``mara``, ``kitchen`` and ``lantern`` without images."""
    name = actions.create_world(f"w{uuid.uuid4().hex[:8]}", "Flat ink.")
    actions.create_asset(name, "character", "mara", "A girl.")
    actions.create_asset(name, "location", "kitchen", "A kitchen.")
    actions.create_asset(name, "object", "lantern", "A lantern.")
    return name


@pytest.fixture
def piece(world):
    return actions.create_piece(world, "Pilot", text=SCRIPT)


def vary(world: str, variation: str = "older", description: str = "A woman, grey hair.", name: str = "mara",
         kind: str = "character") -> dict:
    """A new variation of an asset's preferred image, saved and not rendered. Returns the target that renders it."""
    asset = actions.worlds.find_asset(actions.worlds.read_world(world), kind, name)
    actions.create_asset(world, kind, name, description, variation, based_on=asset["preferred"])
    return {"kind": "asset", "id": name, "asset_type": kind, "variation": variation}


def render(world: str, *targets: dict, piece: str | None = None, **options) -> list[dict]:
    """Generate, wait for the end, and return how each render ended."""
    actions.generate(world, [actions.Target(**target) for target in targets], piece, **options)
    while renders.rendering(world):
        time.sleep(0.01)
    return renders.last_renders(world)


def shots(world: str, piece: str) -> list[dict]:
    return actions.pieces.shots_of(actions.view_piece(world, piece))


def finish(world: str, piece: str) -> dict:
    """Check the piece, render its frames and its first clip, and return the view."""
    assert actions.check_piece(world, piece) == []
    render(world, *({"kind": "frame", "id": shot["id"]} for shot in shots(world, piece)), piece=piece)
    clips = actions.view_piece(world, piece)["clips"]
    if clips:
        render(world, {"kind": "clip", "id": clips[0]["id"]}, piece=piece)
    return actions.view_piece(world, piece)
