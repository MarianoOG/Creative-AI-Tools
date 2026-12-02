"""What keeps frames and videos current, what makes them stale, and what a render may not do twice."""

import base64
import io
import threading
import time
import uuid

from fastapi.testclient import TestClient
from PIL import Image

from app.assets import generation, library, story
from app.assets.worlds import create_world
from app.main import app
from tests.test_story import TEXT, calls, world  # noqa: F401 (fixtures)

client = TestClient(app)


def _file(world_name: str, episode: str, name: str):
    path = story.shots_dir(world_name, episode) / name
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(b"data")
    return path


def _shots(world_name: str, episode: str):
    return story.read_episode(world_name, episode)["scenes"][0]["shots"]


def _framed_episode(world_name: str):
    """An episode of TEXT (two shots in one scene), each shot with a frame and a video."""
    episode = story.create_episode(world_name, "Pilot")
    shots = story.save_text(world_name, episode, TEXT)["episode"]["scenes"][0]["shots"]
    for shot in shots:
        story.set_shot_file(world_name, episode, shot["id"], "final", _file(world_name, episode, f"f-{shot['id']}.jpg"))
        story.set_shot_file(world_name, episode, shot["id"], "video", _file(world_name, episode, f"v-{shot['id']}.mp4"))
    return episode, [shot["id"] for shot in shots]


def test_a_new_aspect_ratio_makes_frames_stale(world, calls):
    episode, _ = _framed_episode(world)
    assert not any(shot["final_stale"] for shot in _shots(world, episode))
    story.set_settings(world, episode, aspect_ratio="portrait")
    assert all(shot["final_stale"] for shot in _shots(world, episode))
    story.set_settings(world, episode, aspect_ratio="landscape")
    assert not any(shot["final_stale"] for shot in _shots(world, episode))


def test_ending_on_the_next_frame_makes_the_video_stale(world, calls):
    episode, (first, second) = _framed_episode(world)
    story.set_shot(world, episode, first, end_on_next=True)
    assert _shots(world, episode)[0]["video_stale"]
    # Rendered again with the end frame, it is current; a new next frame makes it stale again.
    story.set_shot_file(world, episode, first, "video", _file(world, episode, "v2.mp4"))
    assert not _shots(world, episode)[0]["video_stale"]
    story.set_shot_file(world, episode, second, "final", _file(world, episode, "f2.jpg"))
    assert _shots(world, episode)[0]["video_stale"]


def test_renaming_keeps_frames_current_and_renames_cues(world, calls):
    episode, _ = _framed_episode(world)
    story.rename_references(world, "characters", "mara", "mara_jones")
    view = story.read_episode(world, episode)
    shot = view["scenes"][0]["shots"][0]
    assert shot["characters"] == ["mara_jones"] and shot["dialogue"][0]["cue"] == "MARA JONES"
    assert not shot["final_stale"] and not shot["video_stale"] and shot["missing"] is not None


def test_deleting_an_asset_drops_its_tags(world, calls):
    episode, _ = _framed_episode(world)
    used = client.get("/assets", params={"world": world, "asset_type": "character"}).json()["assets"][0]["used_in"]
    assert used == {"count": 2, "episodes": ["Pilot"]}
    assert client.delete("/assets", params={"world": world, "asset_type": "character", "name": "mara"}).status_code == 204
    view = story.read_episode(world, episode)
    assert all(shot["characters"] == [] for shot in view["scenes"][0]["shots"])
    assert not any(shot["final_stale"] for shot in view["scenes"][0]["shots"])


def test_a_deleted_variation_falls_back_to_the_preferred_image(world, calls):
    episode, (first, _) = _framed_episode(world)
    for name in ("original", "older"):
        library.put_variation(world, "character", "mara",
                              {"name": name, "description": "", "provider": "", "image": "x.jpg", "references": []})
    story.set_shot(world, episode, first, characters=["mara:older"])
    client.delete("/assets", params={"world": world, "asset_type": "character", "name": "mara", "variation": "older"})
    assert _shots(world, episode)[0]["characters"] == ["mara"]


def _jpeg() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (8, 8), "grey").save(buffer, "JPEG")
    return buffer.getvalue()


def test_a_variation_renders_once_however_often_it_is_asked(monkeypatch):
    renders = []

    def slow(task):
        renders.append(task)
        time.sleep(0.3)
        return _jpeg(), 0.05

    monkeypatch.setattr(generation, "_runware_bytes", slow)
    name = create_world(f"w{uuid.uuid4().hex[:8]}", style="flat")
    library.create_asset(name, "character", "fox", "A fox.")
    form = {"world": name, "asset_type": "character", "name": "fox", "variation": "older"}
    codes = []
    threads = [threading.Thread(target=lambda: codes.append(client.post("/assets/variations", data=form).status_code))
               for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(codes) == [200, 409] and len(renders) == 1


def test_uploads_are_kept_only_when_the_render_works(monkeypatch):
    name = create_world(f"w{uuid.uuid4().hex[:8]}", style="flat")
    library.create_asset(name, "character", "fox", "A fox.")
    form = {"world": name, "asset_type": "character", "name": "fox", "variation": "older"}
    upload = {"uploads": ("ref.png", _jpeg(), "image/png")}

    def broken(task):
        raise RuntimeError("down")

    monkeypatch.setattr(generation, "_runware_bytes", broken)
    assert client.post("/assets/variations", data=form, files=upload).status_code == 502
    references = library.references_dir(name)
    assert not references.is_dir() or not any(references.iterdir())

    monkeypatch.setattr(generation, "_runware_bytes", lambda task: (_jpeg(), 0.05))
    asset = client.post("/assets/variations", data=form, files=upload).json()["asset"]
    kept = asset["variations"][0]["references"]
    assert len(kept) == 1 and (references / kept[0]).is_file()


def test_a_new_episode_needs_nothing_reprocessed(world):
    episode = story.create_episode(world, "Pilot")
    plan = story.reprocess_preview(world, episode)
    assert plan["ids"] == 0 and not story.read_episode(world, episode)["lint"]


def test_location_variations_are_drawn_from_the_preferred_panorama(monkeypatch):
    sent = []
    monkeypatch.setattr(generation, "_runware_bytes", lambda task: (sent.append(task), (_jpeg(), 0.05))[1])
    name = create_world(f"w{uuid.uuid4().hex[:8]}", style="flat")
    library.create_asset(name, "location", "dock", "A dock.")
    form = {"world": name, "asset_type": "location", "name": "dock"}
    client.post("/assets/variations", data=form)
    client.post("/assets/variations", data={**form, "variation": "night", "description": "After dusk."})
    client.patch("/assets", json={**form, "preferred": "night"})
    # With the panorama deleted, a new variation is still drawn from the preferred one (night), not the first.
    client.delete("/assets", params={**form, "variation": "panorama"})
    storm = client.post("/assets/variations", data={**form, "variation": "storm", "description": "Rain."})
    assert storm.status_code == 200 and len(sent[-1]["inputs"]["referenceImages"]) == 1
    night = next(v for v in storm.json()["asset"]["variations"] if v["name"] == "night")
    night_image = library.image_path(name, "location", night)
    assert sent[-1]["inputs"]["referenceImages"][0].endswith(base64.b64encode(night_image.read_bytes()).decode())
