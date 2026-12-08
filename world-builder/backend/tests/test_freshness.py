"""What keeps frames and clip videos current, what makes them stale, and what a render may not do twice."""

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


def _file(world_name: str, piece: str, name: str):
    path = story.shots_dir(world_name, piece) / name
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(b"data")
    return path


def _shots(world_name: str, piece: str):
    return story.read_piece(world_name, piece)["scenes"][0]["shots"]


def _clip(world_name: str, piece: str):
    return story.read_piece(world_name, piece)["clips"][0]


def _framed_piece(world_name: str):
    """A piece of TEXT (two shots in one scene, one clip), each shot tagged with mara and given a frame, and the
    clip given a video."""
    piece = story.create_piece(world_name, "Pilot")
    shots = story.save_text(world_name, piece, TEXT)["piece"]["scenes"][0]["shots"]
    for shot in shots:
        story.set_shot(world_name, piece, shot["id"], characters=["mara"], objects=[])
        story.set_shot_final(world_name, piece, shot["id"], _file(world_name, piece, f"f-{shot['id']}.jpg"))
    clip = story.clip_for_render(world_name, piece, story.WHOLE_PIECE)
    path = story.clips_dir(world_name, piece) / "v.mp4"
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(b"mp4")
    story.set_clip_video(world_name, piece, story.WHOLE_PIECE, path, clip["_video_hash"])
    return piece, [shot["id"] for shot in shots]


def test_a_new_aspect_ratio_makes_frames_stale(world, calls):
    piece, _ = _framed_piece(world)
    assert not any(shot["final_stale"] for shot in _shots(world, piece))
    story.set_settings(world, piece, aspect_ratio="portrait")
    assert all(shot["final_stale"] for shot in _shots(world, piece))
    story.set_settings(world, piece, aspect_ratio="landscape")
    assert not any(shot["final_stale"] for shot in _shots(world, piece))


def test_what_makes_a_clip_video_stale(world, calls):
    piece, (first, second) = _framed_piece(world)
    assert _clip(world, piece)["video_path"] and not _clip(world, piece)["video_stale"]
    # A new length, a key frame left out, or new text: each changes what the clip would be sent.
    story.set_clip(world, piece, story.WHOLE_PIECE, 20)
    assert _clip(world, piece)["video_stale"]
    story.set_clip(world, piece, story.WHOLE_PIECE, 10)
    assert not _clip(world, piece)["video_stale"]
    story.set_shot(world, piece, second, keyframe=False)
    assert _clip(world, piece)["video_stale"]
    story.set_shot(world, piece, second, keyframe=True)
    story.save_text(world, piece, TEXT.replace("Mara walks in.", "Mara runs in."))
    assert _clip(world, piece)["video_stale"]
    # Dialogue is not sent, so changing it keeps the video current.
    story.save_text(world, piece, TEXT)
    story.save_text(world, piece, TEXT.replace("Hello?", "Anyone?"))
    assert not _clip(world, piece)["video_stale"]


def test_the_old_video_stays_on_disk(world, calls):
    piece, _ = _framed_piece(world)
    old = story.clips_dir(world, piece) / "v.mp4"
    new = story.clips_dir(world, piece) / "v2.mp4"
    new.write_bytes(b"mp4")
    story.set_clip_video(world, piece, story.WHOLE_PIECE, new, "x")
    assert old.is_file() and _clip(world, piece)["video_path"].endswith("v2.mp4")


def test_renaming_keeps_frames_current_and_renames_cues(world, calls):
    piece, _ = _framed_piece(world)
    story.rename_references(world, "characters", "mara", "mara_jones")
    view = story.read_piece(world, piece)
    shot = view["scenes"][0]["shots"][0]
    assert shot["characters"] == ["mara_jones"] and shot["dialogue"][0]["cue"] == "MARA JONES"
    assert not shot["final_stale"]
    assert not view["clips"][0]["video_stale"]


def test_deleting_an_asset_drops_its_tags(world, calls):
    piece, _ = _framed_piece(world)
    used = client.get("/assets", params={"world": world, "asset_type": "character"}).json()["assets"][0]["used_in"]
    assert used == {"count": 2, "pieces": ["Pilot"]}
    assert client.delete("/assets", params={"world": world, "asset_type": "character", "name": "mara"}).status_code == 204
    view = story.read_piece(world, piece)
    assert all(shot["characters"] == [] for shot in view["scenes"][0]["shots"])
    assert not any(shot["final_stale"] for shot in view["scenes"][0]["shots"])


def test_a_deleted_variation_falls_back_to_the_preferred_image(world, calls):
    piece, (first, _) = _framed_piece(world)
    for name in ("original", "older"):
        library.put_variation(world, "character", "mara",
                              {"name": name, "description": "", "provider": "", "image": "x.jpg", "references": []})
    story.set_shot(world, piece, first, characters=["mara:older"])
    client.delete("/assets", params={"world": world, "asset_type": "character", "name": "mara", "variation": "older"})
    assert _shots(world, piece)[0]["characters"] == ["mara"]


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


def test_a_new_piece_needs_nothing_reprocessed(world):
    piece = story.create_piece(world, "Pilot")
    plan = story.reprocess_preview(world, piece)
    assert plan["ids"] == 0 and not story.read_piece(world, piece)["lint"]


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
