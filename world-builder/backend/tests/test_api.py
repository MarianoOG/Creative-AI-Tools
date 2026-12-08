"""The piece routes, end to end through FastAPI (Jev, Gemini and the video model are faked)."""

import uuid

from fastapi.testclient import TestClient

from app.assets import video
from app.assets.worlds import create_world
from app.main import app
from tests.test_story import CLIPS, calls  # noqa: F401 (fixture)

client = TestClient(app)


def test_piece_routes(calls):
    world = create_world(f"w{uuid.uuid4().hex[:8]}", style="flat")
    base = f"/worlds/{world}/pieces"
    name = client.post(base, json={"title": "Pilot"}).json()["name"]
    assert client.get(f"{base}/{name}").json()["type"] == "video"

    preview = client.post(f"{base}/{name}/preview", json={"text": CLIPS}).json()
    assert preview["summary"]["changed"] and any(e["type"] == "heading" for e in preview["elements"])
    saved = client.put(f"{base}/{name}/text", json={"text": CLIPS}).json()
    arrival, garden = saved["piece"]["clips"]
    assert arrival["shot_count"] == 2 and not calls

    clip_url = f"{base}/{name}/clips/{arrival['id']}"
    assert client.patch(clip_url, json={"duration": 24}).json()["clips"][0]["duration"] == 24
    assert client.patch(clip_url, json={"duration": 31}).status_code in (400, 422)
    shot = arrival["shots"][0]
    patched = client.patch(f"{base}/{name}/shots/{shot}", json={"keyframe": False}).json()
    assert patched["scenes"][0]["shots"][0]["keyframe"] is False
    assert client.patch(f"{base}/{name}", json={"aspect_ratio": "square"}).json()["aspect_ratio"] == "square"
    assert client.patch(f"{base}/{name}", json={"type": "still"}).json()["clips"] == []
    client.patch(f"{base}/{name}", json={"type": "video"})

    # Generating waits for a check of the current text.
    assert client.post(f"{clip_url}/video").status_code == 409
    checked = client.post(f"{clip_url}/check").json()
    assert checked["warning"] is None and checked["piece"]["clips"][0]["check"]["missing"] == ["Camera"]
    assert client.post(f"{base}/{name}/clips/nope/check").status_code == 404
    assert client.post(f"{base}/{name}/clips/nope/video").status_code == 404
    assert client.post(f"{base}/{name}/shots/nope/generate").status_code == 404
    assert client.get(f"{base}/{name}/versions").json()["versions"]
    listed = client.get(base).json()["pieces"][0]
    assert listed["clip_count"] == 2 and listed["type"] == "video"


def test_a_checked_clip_renders_with_its_references(calls, monkeypatch):
    sent = []

    def fake(world, label, description, labels, references, style, directory, duration, model=None, ratio=None):
        sent.append((description, labels, duration, ratio))
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"abcd-{label}.mp4"
        path.write_bytes(b"mp4")
        return path

    monkeypatch.setattr(video, "generate_video", fake)
    world = create_world(f"w{uuid.uuid4().hex[:8]}", style="flat")
    base = f"/worlds/{world}/pieces"
    name = client.post(base, json={"title": "Pilot", "aspect_ratio": "portrait"}).json()["name"]
    clip = client.put(f"{base}/{name}/text", json={"text": CLIPS}).json()["piece"]["clips"][1]
    url = f"{base}/{name}/clips/{clip['id']}"
    client.post(f"{url}/check")
    rendered = client.post(f"{url}/video").json()["clips"][1]
    assert rendered["video_path"] and not rendered["video_stale"] and "_video_hash" not in rendered
    description, labels, duration, ratio = sent[0]
    assert "Mara runs out." in description and duration == 10 and ratio == "9:16"


def test_options_name_the_clip_model_and_checks():
    options = client.get("/assets/options").json()
    assert options["piece_types"] == {"video": "Video", "still": "Still"}
    assert options["video"]["durations"][0] == 4 and options["video"]["durations"][-1] == 30
    assert options["video"]["max_references"] == 10 and options["clip_checks"] and options["elsewhere_kinds"]


def test_renders_in_progress_are_listed_per_world():
    from app.routers.common import rendering
    world = create_world(f"w{uuid.uuid4().hex[:8]}", style="flat")
    assert client.get(f"/worlds/{world}/renders").json() == {"renders": []}
    with rendering([(world, "pilot", "c1", "video")], "Clip 1 (Arrival, 10 s)", world=world, piece="pilot",
                   kind="video", unit="c1"):
        render, = client.get(f"/worlds/{world}/renders").json()["renders"]
        assert render["what"] == "Clip 1 (Arrival, 10 s)" and render["unit"] == "c1" and render["seconds"] >= 0
    assert client.get(f"/worlds/{world}/renders").json() == {"renders": []}
