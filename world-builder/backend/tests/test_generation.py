"""Rendering through Runware: the task each model is sent, and how locations become panoramas (Runware is faked)."""

import base64
import io
import uuid

from fastapi.testclient import TestClient
from PIL import Image

from app.assets import generation, library
from app.assets.generation import image_size, runware_task
from app.assets.prompt_manager import build_prompt
from app.assets.worlds import create_world
from app.main import app

client = TestClient(app)


def _jpeg(width: int, height: int) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (width, height), "grey").save(buffer, "JPEG")
    return buffer.getvalue()


def test_tasks_per_model():
    gpt = runware_task("gpt-image-sunburst", "a forest", image_size("gpt-image-sunburst", "panorama", "2K"), "high")
    assert gpt["model"] == "openai:gpt-image@2.6-sunburst" and (gpt["width"], gpt["height"]) == (3072, 1024)
    assert gpt["settings"] == {"quality": "high"} and "steps" not in gpt and gpt["includeCost"]

    frame = runware_task("gpt-image-flare", "a frame", image_size("gpt-image-flare", "landscape", "1K"), "frame",
                         ["data:image/jpeg;base64,AAAA"])
    assert frame["model"] == "openai:gpt-image@2.6-flare" and frame["settings"] == {"quality": "medium"}
    assert frame["inputs"] == {"referenceImages": ["data:image/jpeg;base64,AAAA"]}

    assert image_size("nano-banana", "panorama", "1K") == (1584, 672)  # no 3:1 preset: 21:9
    nano = runware_task("nano-banana", "a forest", image_size("nano-banana", "landscape", "1K"), "frame")
    assert nano["model"] == "google:nano-banana@2.1" and (nano["width"], nano["height"]) == (1376, 768)
    assert nano["settings"] == {"thinkingLevel": "high"}

    klein = runware_task("flux-3-klein", "a forest", image_size("flux-3-klein", "panorama", "2K"), "high")
    assert klein["model"] == "bfl:flux@3-image-klein" and (klein["width"], klein["height"]) == (3072, 1024)
    assert "settings" not in klein and "steps" not in klein

    flux = runware_task("flux-3", "a forest", image_size("flux-3", "landscape", "2K"), "high")
    assert flux["model"] == "bfl:flux@3-image" and (flux["width"], flux["height"]) == (2736, 1536)


def test_location_prompts():
    first = build_prompt("location", "A forest.", "flat")
    assert "panoramic" in first and "3:1" in first
    later = build_prompt("location", "A forest at night.", "flat", clause="location_variation", view="variation")
    assert "same wide 3:1 panoramic composition" in later


def test_locations_render_as_panoramas(monkeypatch):
    sent = []

    def fake_runware(task):
        sent.append(task)
        return _jpeg(task["width"] // 16, task["height"] // 16), 0.07

    monkeypatch.setattr(generation, "_runware_bytes", fake_runware)
    world = create_world(f"w{uuid.uuid4().hex[:8]}", style="flat")
    client.post("/assets", json={"world": world, "asset_type": "location", "name": "forest", "description": "A forest."})

    form = {"world": world, "asset_type": "location", "name": "forest", "provider": "gpt-image-sunburst"}
    first = client.post("/assets/variations", data={**form, "variation": "ignored"}).json()["asset"]
    assert [v["name"] for v in first["variations"]] == ["panorama"] and first["preferred"] == "panorama"
    assert first["variations"][0]["provider"] == "gpt-image-sunburst"
    assert (sent[0]["width"], sent[0]["height"]) == (3072, 1024) and "inputs" not in sent[0]

    assert client.post("/assets/variations", data={**form, "variation": "night"}).status_code == 422
    night = client.post("/assets/variations", data={**form, "variation": "night", "description": "After dusk."})
    assert night.status_code == 200 and len(sent[1]["inputs"]["referenceImages"]) == 1
    assert (sent[1]["width"], sent[1]["height"]) == (3072, 1024)


def test_older_locations_keep_their_first_image_as_base(monkeypatch):
    sent = []
    monkeypatch.setattr(generation, "_runware_bytes", lambda task: (sent.append(task), (_jpeg(64, 36), 0.05))[1])
    world = create_world(f"w{uuid.uuid4().hex[:8]}", style="flat")
    library.create_asset(world, "location", "market", "A market.")
    old = library.references_dir(world).parent / "locations" / "old-market-establishing.jpg"
    old.parent.mkdir(parents=True, exist_ok=True)
    old.write_bytes(_jpeg(64, 36))
    for name in ("establishing", "reverse"):
        library.put_variation(world, "location", "market",
                              {"name": name, "description": "", "provider": "gemini", "image": old.name, "references": []})

    result = client.post("/assets/regenerate", json={"world": world, "asset_type": "location", "name": "market", "provider": "gpt-image-sunburst"}).json()
    assert result["warning"] is None and len(sent) == 2
    # The base (establishing) renders first, from the description, as a panorama; reverse is drawn from it.
    assert "inputs" not in sent[0] and (sent[0]["width"], sent[0]["height"]) == (3072, 1024)
    assert len(sent[1]["inputs"]["referenceImages"]) == 1
    assert base64.b64decode(sent[1]["inputs"]["referenceImages"][0].split(",", 1)[1])[:2] == b"\xff\xd8"


def test_clip_lengths_and_reference_limit(tmp_path):
    import pytest

    from app.assets import video

    frame = tmp_path / "frame.jpg"
    with pytest.raises(ValueError, match="not 31"):
        video.generate_video("w", "c-clip", "A shot.", [], [], "flat", tmp_path, duration=31)
    with pytest.raises(ValueError, match="not 3"):
        video.generate_video("w", "c-clip", "A shot.", [], [], "flat", tmp_path, duration=3)
    with pytest.raises(ValueError, match="at most 10"):
        video.generate_video("w", "c-clip", "A shot.", ["x"] * 11, [frame] * 11, "flat", tmp_path, duration=10)
    assert video.DEFAULT_VIDEO_MODEL == "magi-2" and video.DURATIONS == tuple(range(4, 31))
    assert video.DEFAULT_DURATION == 10 and video.price(10) == 0.8


def test_a_clip_is_sent_its_references_and_says_which_is_which(monkeypatch, tmp_path):
    from app.assets import video

    sheet, frame = tmp_path / "sheet.jpg", tmp_path / "frame.jpg"
    sheet.write_bytes(_jpeg(3072, 1024))
    frame.write_bytes(_jpeg(1360, 768))
    sent = []

    def fake_post(tasks):
        sent.extend(tasks)
        if tasks[0]["taskType"] == "getResponse":
            return {"data": [{"taskUUID": tasks[0]["taskUUID"], "videoBase64Data": base64.b64encode(b"mp4").decode(),
                              "cost": 0.8}]}
        return {"data": []}

    monkeypatch.setattr(video, "_post", fake_post)
    monkeypatch.setattr(video, "_POLL_SECONDS", 0)
    monkeypatch.setattr(video.costs, "record", lambda *args, **kwargs: None)

    path = video.generate_video("w", "c1-clip", "INT. KITCHEN - DAY\n\nMara walks in.", ["mara (character design)",
                                "key frame of shot 1.1"], [sheet, frame], "flat", tmp_path, duration=10, ratio="9:16")
    task = sent[0]
    assert path.read_bytes() == b"mp4" and path.name.endswith("-c1-clip.mp4")
    assert task["model"] == "sandai:magi@2" and task["duration"] == 10
    assert (task["width"], task["height"]) == (1080, 1920)
    assert len(task["inputs"]["referenceImages"]) == 2 and "frameImages" not in task["inputs"]
    prompt = task["positivePrompt"]
    assert prompt.startswith("Reference images, in order:\nImage 1: mara (character design)\nImage 2: key frame")
    assert "Mara walks in." in prompt and "Style: flat" in prompt and "no voices" in prompt
    sent.clear()
    video.generate_video("w", "c1-clip", "Mara walks in.", [], [], "flat", tmp_path, duration=4)
    assert "inputs" not in sent[0] and "Reference images" not in sent[0]["positivePrompt"]


def test_characters_render_as_wide_sheets_with_a_face_close_up(monkeypatch):
    sent = []
    monkeypatch.setattr(generation, "_runware_bytes", lambda task: (sent.append(task), (_jpeg(64, 21), 0.05))[1])
    world = create_world(f"w{uuid.uuid4().hex[:8]}", style="flat")
    client.post("/assets", json={"world": world, "asset_type": "character", "name": "fox", "description": "A fox."})

    form = {"world": world, "asset_type": "character", "name": "fox", "provider": "gpt-image-sunburst"}
    assert client.post("/assets/variations", data={**form, "variation": "young"}).status_code == 200
    assert client.post("/assets/variations", data={**form, "variation": "older", "description": "Grey muzzle."}).status_code == 200
    assert [(task["width"], task["height"]) for task in sent] == [(3072, 1024), (3072, 1024)]
    assert "close-up detail of the face" in sent[0]["positivePrompt"]
