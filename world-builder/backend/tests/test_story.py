"""Episodes on disk: saving text, tags, versions, stale frames and converting episodes from before Fountain."""

import json
import uuid

import pytest

from app.assets import library, story, tagging
from app.assets.worlds import create_world


@pytest.fixture
def world():
    name = create_world(f"w{uuid.uuid4().hex[:8]}", style="flat")
    library.create_asset(name, "character", "mara", "A girl.")
    library.create_asset(name, "location", "kitchen", "A kitchen.")
    library.create_asset(name, "object", "lantern", "A lantern.")
    return name


@pytest.fixture
def calls(monkeypatch):
    """A fake text model: tags every shot with mara and every scene with kitchen, and says nothing is missing."""
    seen = []

    def fake(world_data, scenes):
        seen.append(scenes)
        return {
            "scenes": {scene["key"]: ["kitchen"] for scene in scenes if scene["tag"]},
            "shots": {shot["key"]: {"chars": ["mara"], "objs": [], "missing": ["Camera angle"]}
                      for scene in scenes for shot in scene["shots"]},
        }
    monkeypatch.setattr(tagging, "tag", fake)
    return seen


TEXT = """Title: Pilot

INT. KITCHEN - DAY

Mara walks in.

MARA
Hello?

She sees the lantern.
"""


def test_new_episode_starts_from_the_template(world):
    episode = story.create_episode(world, "Pilot", "A start.", "portrait")
    view = story.read_episode(world, episode)
    assert view["title"] == "Pilot" and view["synopsis"] == "A start." and view["aspect_ratio"] == "portrait"
    assert view["scenes"][0]["heading"] == "INT. PLACE - TIME OF DAY"
    # Every scene and shot has its id from the start, and the template itself raises no problem.
    assert not view["needs_ids"] and not view["problems"]


def test_save_tags_checks_and_keeps_ids(world, calls):
    episode = story.create_episode(world, "Pilot")
    result = story.save_text(world, episode, TEXT)
    view = result["episode"]
    scene = view["scenes"][0]
    assert scene["id"] and scene["locations"] == ["kitchen"]
    first, second = scene["shots"]
    assert first["characters"] == ["mara"] and first["missing"] == ["Camera angle"]
    assert first["dialogue"][0]["text"] == "Hello?"
    assert view["text"] == TEXT and not view["needs_reprocess"]
    assert "[[wb: id=" in (story.episode_dir(world, episode) / story.SCRIPT_FILE).read_text()

    # Saving the same text again changes nothing and asks the model nothing.
    calls.clear()
    again = story.save_text(world, episode, TEXT)
    assert not again["summary"]["changed"] and not calls
    # Editing one shot keeps both ids and asks only about that shot.
    edited = story.save_text(world, episode, TEXT.replace("Mara walks in.", "Mara walks in, slowly."))
    assert [shot["id"] for shot in edited["episode"]["scenes"][0]["shots"]] == [first["id"], second["id"]]
    assert edited["summary"]["shots"]["modified"] == 1
    assert [shot["key"] for scene in calls[0] for shot in scene["shots"]] == [first["id"]]


def test_hand_tags_survive_edits(world, calls):
    episode = story.create_episode(world, "Pilot")
    shot = story.save_text(world, episode, TEXT)["episode"]["scenes"][0]["shots"][0]
    story.set_shot(world, episode, shot["id"], characters=[], objects=["lantern"], duration=8)
    view = story.save_text(world, episode, TEXT.replace("Mara walks in.", "Mara walks in, slowly."))["episode"]
    edited = view["scenes"][0]["shots"][0]
    assert edited["characters"] == [] and edited["objects"] == ["lantern"] and edited["duration"] == 8


def test_failed_tagging_still_saves(world, monkeypatch):
    def broken(*_):
        raise RuntimeError("no key")
    monkeypatch.setattr(tagging, "tag", broken)
    episode = story.create_episode(world, "Pilot")
    result = story.save_text(world, episode, TEXT)
    assert "no key" in result["warning"]
    assert result["episode"]["scenes"][0]["shots"][0]["id"]
    assert result["episode"]["needs_reprocess"]


def test_stale_frames_versions_and_restore(world, calls):
    episode = story.create_episode(world, "Pilot")
    shot = story.save_text(world, episode, TEXT)["episode"]["scenes"][0]["shots"][0]
    frame = story.shots_dir(world, episode) / f"abcd1234-{shot['id']}-final.jpg"
    frame.parent.mkdir(exist_ok=True)
    frame.write_bytes(b"jpg")
    story.set_shot_file(world, episode, shot["id"], "final", frame)
    assert not story.read_episode(world, episode)["scenes"][0]["shots"][0]["final_stale"]

    preview = story.preview(world, episode, TEXT.replace("Mara walks in.", "Mara runs in."))
    assert preview["summary"]["stale"] == {"frames": 1, "videos": 0}
    edited = story.save_text(world, episode, TEXT.replace("Mara walks in.", "Mara runs in."))["episode"]
    assert edited["scenes"][0]["shots"][0]["final_stale"]

    removed = story.save_text(world, episode, TEXT.replace("Mara walks in.\n\nMARA\nHello?\n\n", ""))
    assert removed["summary"]["unlinked"]["frames"] == 1
    assert [entry["id"] for entry in removed["episode"]["unlinked"]] == [shot["id"]]

    # Restoring the version before the removal links the frame again.
    versions = story.list_versions(world, episode)
    restored = story.restore_version(world, episode, versions[0]["name"])
    assert restored["scenes"][0]["shots"][0]["id"] == shot["id"]
    assert restored["scenes"][0]["shots"][0]["final_path"] and not restored["unlinked"]


def test_reprocess_fills_in_an_edited_file(world, calls):
    episode = story.create_episode(world, "Pilot")
    story.save_text(world, episode, TEXT)
    path = story.episode_dir(world, episode) / story.SCRIPT_FILE
    path.write_text(path.read_text() + "\nA shot added in another app.\n")
    assert story.reprocess_preview(world, episode)["ids"] == 1
    view = story.reprocess(world, episode)["episode"]
    assert all(shot["id"] and shot["tagged"] for shot in view["scenes"][0]["shots"])


def test_unknown_names_are_problems(world, calls):
    episode = story.create_episode(world, "Pilot")
    text = TEXT.replace("MARA\nHello?", "GHOST\nBoo.")
    view = story.save_text(world, episode, text)["episode"]
    assert any("GHOST speaks" in problem["message"] for problem in view["problems"])


def test_rename_references(world, calls):
    episode = story.create_episode(world, "Pilot")
    story.save_text(world, episode, TEXT)
    story.rename_references(world, "characters", "mara", "mara_jones")
    assert story.read_episode(world, episode)["scenes"][0]["shots"][0]["characters"] == ["mara_jones"]


def test_converts_an_episode_from_before_fountain(world):
    directory = story.episodes_dir(world) / "old"
    (directory / "scene1").mkdir(parents=True)
    (directory / "scene1" / "11111111-shot1-final.jpg").write_bytes(b"jpg")
    (directory / "scene1" / "22222222-shot1-video.mp4").write_bytes(b"mp4")
    (directory / "script.json").write_text(json.dumps({
        "title": "Old one", "synopsis": "Before.", "aspect_ratio": "square", "final_provider": "runware",
        "scenes": [{
            "id": "scene1", "heading": "the kitchen", "summary": "Mara arrives.",
            "characters": ["mara"], "locations": ["kitchen"], "objects": ["lantern"],
            "shots": [
                {"id": "shot1", "type": "Wide shot", "action": "MARA", "final": "11111111-shot1-final.jpg",
                 "video": "22222222-shot1-video.mp4", "duration": 8, "camera": "Push in", "end_on_next": True},
                {"id": "shot2", "type": None, "action": "", "camera": "Static"},
            ],
        }],
    }))
    view = story.read_episode(world, "old")
    assert view["title"] == "Old one" and view["aspect_ratio"] == "square" and view["final_provider"] == "nano-banana"
    scene = view["scenes"][0]
    assert scene["heading"] == "the kitchen" and scene["summary"] == "Mara arrives." and scene["locations"] == ["kitchen"]
    first, second = scene["shots"]
    assert first["action"] == "Wide shot. MARA Camera: push in."
    assert first["characters"] == ["mara"] and first["objects"] == ["lantern"]
    assert first["duration"] == 8 and first["end_on_next"]
    assert first["final_path"] and first["video_path"] and not first["final_stale"] and not first["video_stale"]
    assert second["action"] == "(No action yet.)"
    assert (directory / "script.json").is_file()


def test_episodes_are_listed_newest_first(world):
    names = [story.create_episode(world, title) for title in ("First", "Second", "Third")]
    assert story.list_episodes(world) == names[::-1]
    # Saving an older episode does not move it up: the order is by when each was created.
    story.set_settings(world, names[0], aspect_ratio="portrait")
    assert story.list_episodes(world)[-1] == names[0]


def test_the_video_model_is_kept_per_episode(world):
    episode = story.create_episode(world, "Pilot")
    assert story.read_episode(world, episode)["video_model"] == "minimax-h3-fast"
    story.set_settings(world, episode, video_model="gemini-omni-flash-1.2")
    assert story.read_episode(world, episode)["video_model"] == "gemini-omni-flash-1.2"
    with pytest.raises(ValueError):
        story.set_settings(world, episode, video_model="no-such-model")


def test_the_model_only_adds_tags(world, monkeypatch):
    """An edit re-asks the model, but it never takes away a tag or changes a scene's location."""
    library.create_asset(world, "character", "tom", "A boy.")
    library.create_asset(world, "location", "garden", "A garden.")
    replies = [("kitchen", ["mara"]), ("garden", ["tom"])]

    def fake(world_data, scenes):
        location, chars = replies.pop(0)
        return {
            "scenes": {scene["key"]: [location] for scene in scenes if scene["tag"]},
            "shots": {shot["key"]: {"chars": chars, "objs": [], "missing": []}
                      for scene in scenes for shot in scene["shots"]},
        }
    monkeypatch.setattr(tagging, "tag", fake)
    episode = story.create_episode(world, "Pilot")
    story.save_text(world, episode, TEXT)
    edited = TEXT.replace("INT. KITCHEN - DAY", "INT. KITCHEN - NIGHT").replace("Mara walks in.", "Mara walks in with Tom.")
    view = story.save_text(world, episode, edited)["episode"]
    scene = view["scenes"][0]
    assert scene["locations"] == ["kitchen"]
    assert scene["shots"][0]["characters"] == ["mara", "tom"]


def test_frame_and_video_prompts_use_their_own_part():
    scene = {"heading": "INT. KITCHEN - DAY", "summary": ""}
    shot = {"action": "Frame: Mara in the door, scared.\nAnimation: She walks in."}
    frame = story.frame_description(scene, shot, [])
    video = story.shot_description(scene, shot, [])
    assert "Mara in the door, scared." in frame and "walks in" not in frame and "Frame:" not in frame
    assert "She walks in." in video and "scared" not in video and "Animation:" not in video
    plain = {"action": "Mara walks in."}
    assert "Mara walks in." in story.frame_description(scene, plain, []) and "Mara walks in." in story.shot_description(scene, plain, [])


def test_cast_lines_describe_only_assets_without_an_image():
    from app.routers.story import _cast_line
    assets = {"mara": {"name": "mara", "description": "A girl.", "variations": []}}
    assert _cast_line(assets, "mara", "character", has_image=True) == "mara (character)"
    assert _cast_line(assets, "mara", "character", has_image=False) == "mara (character): A girl."


MIXED = """Title: Pilot

INT. KITCHEN - DAY

Frame: Wide on Mara at the table.
Animation: She lifts the lantern.

A map of the valley, a red line drawn along the river.

Drone footage over the real river at dawn.
"""


@pytest.fixture
def typing_calls(monkeypatch):
    """A fake text model that also answers each shot's type: graphics for the map, footage for the drone."""
    seen = []

    def kind(action):
        return "graphics" if "map" in action else "footage" if "footage" in action else "animation"

    def fake(world_data, scenes):
        seen.append(scenes)
        shots = {}
        for scene in scenes:
            for shot in scene["shots"]:
                result = {"chars": [], "objs": [], "missing": []} if shot.get("tag", True) else {}
                if shot.get("classify"):
                    result["type"] = kind(shot["action"])
                shots[shot["key"]] = result
        return {"scenes": {scene["key"]: ["kitchen"] for scene in scenes if scene["tag"]}, "shots": shots}
    monkeypatch.setattr(tagging, "tag", fake)
    return seen


def test_mixed_media_off_means_every_shot_is_animation(world, typing_calls):
    episode = story.create_episode(world, "Pilot")
    view = story.save_text(world, episode, MIXED)["episode"]
    assert [shot["type"] for shot in view["scenes"][0]["shots"]] == ["animation"] * 3
    # No type is asked while mixed media is off.
    assert not any(shot.get("classify") for scene in typing_calls[-1] for shot in scene["shots"])
    assert sum(1 for item in view["lint"] if item.get("part")) == 2


def test_turning_mixed_media_on_classifies_and_drops_frame_lint(world, typing_calls):
    episode = story.create_episode(world, "Pilot")
    story.save_text(world, episode, MIXED)
    typing_calls.clear()
    view = story.set_settings(world, episode, mixed_media=True)
    shots = view["scenes"][0]["shots"]
    assert [shot["type"] for shot in shots] == ["animation", "graphics", "footage"]
    assert [shot["insert"] for shot in shots] == [False, True, True]
    # Only the types were asked: every shot already had its tags and checklist.
    asked = [shot for scene in typing_calls[0] for shot in scene["shots"]]
    assert all(shot["classify"] and not shot["tag"] for shot in asked)
    # Inserts need no Frame: and Animation: lines, in the saved view and in a preview of unsaved text.
    assert not any(item.get("part") for item in view["lint"])
    preview = story.preview(world, episode, MIXED.replace("at dawn", "at dusk"))
    assert not any(item.get("part") for item in preview["lint"])
    assert not view["needs_reprocess"]

    # Off again: every shot is animation, but the types are kept for the next time it is on.
    off = story.set_settings(world, episode, mixed_media=False)
    assert all(shot["type"] == "animation" for shot in off["scenes"][0]["shots"])
    on = story.set_settings(world, episode, mixed_media=True)
    assert [shot["type"] for shot in on["scenes"][0]["shots"]] == ["animation", "graphics", "footage"]


def test_shot_type_by_hand_survives_edits(world, typing_calls):
    episode = story.create_episode(world, "Pilot")
    story.set_settings(world, episode, mixed_media=True)
    shot = story.save_text(world, episode, MIXED)["episode"]["scenes"][0]["shots"][1]
    assert shot["type"] == "graphics"
    story.set_shot(world, episode, shot["id"], shot_type="footage")
    view = story.save_text(world, episode, MIXED.replace("a red line", "a blue line"))["episode"]
    edited = view["scenes"][0]["shots"][1]
    assert edited["type"] == "footage" and edited["type_manual"] and edited["id"] == shot["id"]
    with pytest.raises(ValueError):
        story.set_shot(world, episode, shot["id"], shot_type="cartoon")


def test_insert_file_is_linked(world, typing_calls):
    episode = story.create_episode(world, "Pilot")
    story.set_settings(world, episode, mixed_media=True)
    shot = story.save_text(world, episode, MIXED)["episode"]["scenes"][0]["shots"][2]
    clip = story.shots_dir(world, episode) / f"abcd1234-{shot['id']}-insert.mp4"
    clip.parent.mkdir(exist_ok=True)
    clip.write_bytes(b"mp4")
    view = story.set_shot_file(world, episode, shot["id"], "insert", clip)
    assert view["scenes"][0]["shots"][2]["insert_path"].endswith("-insert.mp4")
