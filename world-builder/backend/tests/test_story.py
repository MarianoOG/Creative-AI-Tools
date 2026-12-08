"""Pieces on disk: saving text, clips from sections, checks, versions, and converting older episodes."""

import json
import uuid

import pytest

from app.assets import gemini, library, story, tagging
from app.assets.worlds import create_world, world_dir


@pytest.fixture
def world():
    name = create_world(f"w{uuid.uuid4().hex[:8]}", style="flat")
    library.create_asset(name, "character", "mara", "A girl.")
    library.create_asset(name, "location", "kitchen", "A kitchen.")
    library.create_asset(name, "object", "lantern", "A lantern.")
    return name


@pytest.fixture
def calls(monkeypatch):
    """Fake models: Jev tags every shot with mara and every scene with kitchen, says the camera is missing (and the
    angle, for a still shot); Gemini lists one missing object and the voice-over."""
    seen = []

    def jev(world_data, scenes, text, mode):
        seen.append(("jev", scenes, text, mode))
        return {
            "scenes": {scene["key"]: ["kitchen"] for scene in scenes if scene["tag"]},
            "shots": {shot["key"]: {**({"chars": ["mara"], "objs": []} if shot["tag"] else {}),
                                    **({"missing": ["Camera angle"]} if mode == "still" else {})}
                      for scene in scenes for shot in scene["shots"]},
            "missing": ["Camera"] if mode == "video" else [],
        }

    def llm(world_data, text, target):
        seen.append(("gemini", text, target))
        return {"missing_assets": [{"type": "object", "name": "table", "description": "A table."}],
                "build_elsewhere": [{"kind": "voice_over", "what": "Hello?"}]}
    monkeypatch.setattr(tagging, "check", jev)
    monkeypatch.setattr(gemini, "asset_list", llm)
    return seen


TEXT = """Title: Pilot

INT. KITCHEN - DAY

= Mara finds the lantern.

Mara walks in.

MARA
Hello?

She sees the lantern.
"""

CLIPS = """Title: Pilot

# Arrival

INT. KITCHEN - DAY

Mara walks in.

She sees the lantern.

# Garden

EXT. GARDEN - NIGHT

Mara runs out.
"""


def test_new_pieces_start_from_their_type_s_template(world):
    video = story.create_piece(world, "Pilot", "A start.", "portrait")
    view = story.read_piece(world, video)
    assert view["type"] == "video" and view["title"] == "Pilot" and view["aspect_ratio"] == "portrait"
    assert view["scenes"][0]["heading"] == "INT. PLACE - TIME OF DAY"
    assert [clip["title"] for clip in view["clips"]] == ["First clip"] and view["clips"][0]["shot_count"] == 2
    # Every section, scene and shot has its id from the start, and the template raises no problem.
    assert not view["needs_ids"] and not view["problems"] and not view["lint"]
    still = story.read_piece(world, story.create_piece(world, "Book", piece_type="still"))
    assert still["type"] == "still" and still["clips"] == [] and "#" not in still["text"]
    with pytest.raises(ValueError):
        story.create_piece(world, "Odd", piece_type="poster")


def test_saving_calls_no_model_and_keeps_ids(world, calls):
    piece = story.create_piece(world, "Pilot")
    view = story.save_text(world, piece, TEXT)["piece"]
    first, second = view["scenes"][0]["shots"]
    assert first["id"] and second["id"] and not first["tagged"] and not calls
    assert view["text"] == TEXT and "[[wb: id=" in (story.piece_dir(world, piece) / story.SCRIPT_FILE).read_text()
    again = story.save_text(world, piece, TEXT)
    assert not again["summary"]["changed"]
    edited = story.save_text(world, piece, TEXT.replace("Mara walks in.", "Mara walks in, slowly."))
    assert [shot["id"] for shot in edited["piece"]["scenes"][0]["shots"]] == [first["id"], second["id"]]
    assert edited["summary"]["shots"]["modified"] == 1


def test_a_piece_without_sections_is_one_clip(world):
    piece = story.create_piece(world, "Pilot")
    clip, = story.save_text(world, piece, TEXT)["piece"]["clips"]
    assert clip["id"] == story.WHOLE_PIECE and clip["title"] == "Pilot" and clip["shot_count"] == 2
    assert clip["duration"] == 10 and clip["price"] == 0.8 and clip["words"] == 1
    assert "MARA\nHello?" in clip["text"] and "Hello?" not in clip["prompt_text"]
    assert clip["prompt_text"].startswith("INT. KITCHEN - DAY\n\n= Mara finds the lantern.")


def test_sections_make_clips_and_keep_their_ids_through_edits(world):
    piece = story.create_piece(world, "Pilot")
    arrival, garden = story.save_text(world, piece, CLIPS)["piece"]["clips"]
    assert (arrival["title"], arrival["shot_count"], garden["title"], garden["shot_count"]) == ("Arrival", 2, "Garden", 1)
    assert arrival["id"] != garden["id"] and len(arrival["scenes"]) == 1
    # Renamed and moved around, a clip keeps its id (so its video and check) by the shots it holds.
    renamed = CLIPS.replace("# Arrival", "# The kitchen").replace("# Garden", "# Outside")
    after = story.save_text(world, piece, renamed)["piece"]["clips"]
    assert [clip["id"] for clip in after] == [arrival["id"], garden["id"]]
    # A new clip in between gets a new id; the others keep theirs.
    inserted = CLIPS.replace("# Garden", "# Pause\n\nINT. HALL - DAY\n\nMara stops.\n\n# Garden")
    after = story.save_text(world, piece, inserted)["piece"]["clips"]
    assert after[0]["id"] == arrival["id"] and after[2]["id"] == garden["id"] and after[1]["id"] not in (
        arrival["id"], garden["id"])
    # Only the deepest level makes clips; one clip can hold two scenes.
    nested = "Title: Pilot\n\n# Act\n\n## One\n\nINT. A - DAY\n\nA shot.\n\nINT. B - DAY\n\nAnother.\n"
    clip, = story.save_text(world, piece, nested)["piece"]["clips"]
    assert clip["title"] == "One" and len(clip["scenes"]) == 2


def test_check_tags_lists_and_unlocks_the_clip(world, calls):
    piece = story.create_piece(world, "Pilot")
    clip = story.save_text(world, piece, TEXT)["piece"]["clips"][0]
    assert clip["check"] is None and clip["next_steps"][0].startswith("Check this clip")
    result = story.check(world, piece, "clip", clip["id"])
    view, clip = result["piece"], result["piece"]["clips"][0]
    assert result["warning"] is None and [call[0] for call in calls] == ["jev", "gemini"]
    assert calls[0][3] == "video" and calls[1][2] == "video" and "Hello?" in calls[1][1]
    assert view["scenes"][0]["locations"] == ["kitchen"] and view["scenes"][0]["shots"][0]["characters"] == ["mara"]
    assert clip["check"]["missing"] == ["Camera"]
    assert clip["check"]["assets"]["missing_assets"][0]["name"] == "table"
    assert any("table" in step for step in clip["next_steps"])
    # Tags do not change the text, so the check holds; an edit does not.
    assert story.read_piece(world, piece)["clips"][0]["check"]
    edited = story.save_text(world, piece, TEXT.replace("Mara walks in.", "Mara runs in."))["piece"]
    assert edited["clips"][0]["check"] is None


def test_check_only_adds_tags_and_skips_hand_tags(world, calls):
    library.create_asset(world, "location", "garden", "A garden.")
    piece = story.create_piece(world, "Pilot")
    view = story.save_text(world, piece, TEXT)["piece"]
    scene, (first, second) = view["scenes"][0], view["scenes"][0]["shots"]
    story.set_scene(world, piece, scene["id"], ["garden"])
    story.set_shot(world, piece, first["id"], characters=[], objects=["lantern"])
    view = story.check(world, piece, "clip", story.WHOLE_PIECE)["piece"]
    assert view["scenes"][0]["locations"] == ["garden"]
    assert view["scenes"][0]["shots"][0]["characters"] == [] and view["scenes"][0]["shots"][0]["objects"] == ["lantern"]
    assert view["scenes"][0]["shots"][1]["characters"] == ["mara"]
    asked = calls[0][1][0]
    assert not asked["tag"] and [shot["tag"] for shot in asked["shots"]] == [False, True]


def test_a_failing_part_of_the_check_keeps_the_other(world, calls, monkeypatch):
    def broken(*_):
        raise RuntimeError("no key")
    monkeypatch.setattr(gemini, "asset_list", broken)
    piece = story.create_piece(world, "Pilot")
    story.save_text(world, piece, TEXT)
    result = story.check(world, piece, "clip", story.WHOLE_PIECE)
    assert "no key" in result["warning"] and result["piece"]["clips"][0]["check"]["assets"] is None
    monkeypatch.setattr(tagging, "check", broken)
    with pytest.raises(RuntimeError):
        story.check(world, piece, "clip", story.WHOLE_PIECE)


def test_a_still_scene_check_keeps_each_shot_s_answers(world, calls):
    piece = story.create_piece(world, "Book", piece_type="still")
    scene = story.save_text(world, piece, TEXT)["piece"]["scenes"][0]
    assert scene["check"] is None
    view = story.check(world, piece, "scene", scene["id"])["piece"]
    assert calls[0][3] == "still" and calls[1][2] == "image"
    assert view["scenes"][0]["check"]["assets"]["build_elsewhere"][0]["kind"] == "voice_over"
    assert [shot["missing"] for shot in view["scenes"][0]["shots"]] == [["Camera angle"], ["Camera angle"]]
    edited = story.save_text(world, piece, TEXT.replace("She sees", "She spots"))["piece"]
    assert edited["scenes"][0]["check"] is None and edited["scenes"][0]["shots"][0]["missing"] == ["Camera angle"]
    assert edited["scenes"][0]["shots"][1]["missing"] is None


def test_clip_references_key_frames_and_lengths(world):
    piece = story.create_piece(world, "Pilot")
    view = story.save_text(world, piece, TEXT)["piece"]
    scene, (first, second) = view["scenes"][0], view["scenes"][0]["shots"]
    story.set_scene(world, piece, scene["id"], ["kitchen"])
    story.set_shot(world, piece, first["id"], characters=["mara"], objects=[])
    clip = story.read_piece(world, piece)["clips"][0]
    # Tagged, but no images yet: nothing to send, and it says so.
    assert clip["references"] == [] and clip["without_image"] == ["mara", "kitchen"]
    frame = story.shots_dir(world, piece) / f"abcd1234-{second['id']}-final.jpg"
    frame.parent.mkdir(exist_ok=True)
    frame.write_bytes(b"jpg")
    story.set_shot_final(world, piece, second["id"], frame)
    keyframe, = story.read_piece(world, piece)["clips"][0]["references"]
    assert keyframe["kind"] == "keyframe" and keyframe["label"].startswith("key frame of shot 1.2: She sees")
    story.set_shot(world, piece, second["id"], keyframe=False)
    assert story.read_piece(world, piece)["clips"][0]["references"] == []
    assert story.set_clip(world, piece, story.WHOLE_PIECE, 24)["clips"][0]["duration"] == 24
    with pytest.raises(ValueError):
        story.set_clip(world, piece, story.WHOLE_PIECE, 31)


def test_stale_frames_versions_and_restore(world):
    piece = story.create_piece(world, "Pilot")
    shot = story.save_text(world, piece, TEXT)["piece"]["scenes"][0]["shots"][0]
    frame = story.shots_dir(world, piece) / f"abcd1234-{shot['id']}-final.jpg"
    frame.parent.mkdir(exist_ok=True)
    frame.write_bytes(b"jpg")
    story.set_shot_final(world, piece, shot["id"], frame)
    assert not story.read_piece(world, piece)["scenes"][0]["shots"][0]["final_stale"]

    preview = story.preview(world, piece, TEXT.replace("Mara walks in.", "Mara runs in."))
    assert preview["summary"]["stale"] == {"frames": 1}
    edited = story.save_text(world, piece, TEXT.replace("Mara walks in.", "Mara runs in."))["piece"]
    assert edited["scenes"][0]["shots"][0]["final_stale"]

    removed = story.save_text(world, piece, TEXT.replace("Mara walks in.\n\nMARA\nHello?\n\n", ""))
    assert removed["summary"]["unlinked"]["frames"] == 1
    assert [entry["id"] for entry in removed["piece"]["unlinked"]] == [shot["id"]]
    restored = story.restore_version(world, piece, story.list_versions(world, piece)[0]["name"])
    assert restored["scenes"][0]["shots"][0]["id"] == shot["id"]
    assert restored["scenes"][0]["shots"][0]["final_path"] and not restored["unlinked"]


def test_reprocess_gives_ids_to_an_edited_file(world, calls):
    piece = story.create_piece(world, "Pilot")
    story.save_text(world, piece, TEXT)
    path = story.piece_dir(world, piece) / story.SCRIPT_FILE
    path.write_text(path.read_text() + "\n# Later\n\nA shot added in another app.\n")
    assert story.reprocess_preview(world, piece)["ids"] == 2
    view = story.reprocess(world, piece)["piece"]
    assert not view["needs_ids"] and not calls


def test_unknown_names_are_problems(world):
    piece = story.create_piece(world, "Pilot")
    view = story.save_text(world, piece, TEXT.replace("MARA\nHello?", "GHOST\nBoo."))["piece"]
    assert any("GHOST speaks" in problem["message"] for problem in view["problems"])


def test_unknown_tags_are_listed_apart_from_the_script_s_problems(world):
    piece = story.create_piece(world, "Pilot")
    view = story.save_text(world, piece, TEXT)["piece"]
    scene, shot = view["scenes"][0], view["scenes"][0]["shots"][0]
    story.set_scene(world, piece, scene["id"], ["nowhere"])
    story.set_shot(world, piece, shot["id"], characters=["mara", "a_clip"], objects=[])
    view = story.read_piece(world, piece)
    assert not view["problems"]
    assert [(tag["scope"], tag["field"], tag["name"], tag["label"]) for tag in view["unknown_tags"]] == [
        ("scene", "locations", "nowhere", "scene 1"), ("shot", "characters", "a_clip", "shot 1.1")]


def test_episodes_become_video_pieces(world):
    old = world_dir(world) / "episodes" / "pilot"
    old.mkdir(parents=True)
    (old / "script.fountain").write_text("Title: Pilot\n\nINT. A - DAY [[wb: id=s1]]\n\nA shot. [[wb: id=a1; dur=8]]\n")
    (old / "episode.json").write_text(json.dumps({"aspect_ratio": "square", "video_model": "minimax-h3-fast",
                                                  "shots": {"a1": {"video": "shots/old-video.mp4"}}}))
    assert story.list_pieces(world) == ["pilot"]
    view = story.read_piece(world, "pilot")
    assert view["type"] == "video" and view["aspect_ratio"] == "square" and view["clips"][0]["shot_count"] == 1
    moved = world_dir(world) / "pieces" / "pilot"
    assert (moved / "piece.json").is_file() and not (world_dir(world) / "episodes").exists()
    # What the old shot pointed at stays recorded.
    assert story._read(world, "pilot")[1]["shots"]["a1"]["video"] == "shots/old-video.mp4"


def test_converts_an_episode_from_before_fountain(world):
    directory = story.pieces_dir(world) / "old"
    (directory / "scene1").mkdir(parents=True)
    (directory / "scene1" / "11111111-shot1-final.jpg").write_bytes(b"jpg")
    (directory / "script.json").write_text(json.dumps({
        "title": "Old one", "synopsis": "Before.", "aspect_ratio": "square", "final_provider": "runware",
        "scenes": [{
            "id": "scene1", "heading": "the kitchen", "summary": "Mara arrives.",
            "characters": ["mara"], "locations": ["kitchen"], "objects": ["lantern"],
            "shots": [
                {"id": "shot1", "type": "Wide shot", "action": "MARA", "final": "11111111-shot1-final.jpg",
                 "duration": 8, "camera": "Push in"},
                {"id": "shot2", "type": None, "action": "", "camera": "Static"},
            ],
        }],
    }))
    view = story.read_piece(world, "old")
    assert view["title"] == "Old one" and view["aspect_ratio"] == "square" and view["final_provider"] == "nano-banana"
    scene = view["scenes"][0]
    assert scene["heading"] == "the kitchen" and scene["summary"] == "Mara arrives." and scene["locations"] == ["kitchen"]
    first, second = scene["shots"]
    assert first["action"] == "Wide shot. MARA Camera: push in."
    assert first["characters"] == ["mara"] and first["objects"] == ["lantern"]
    assert first["final_path"] and not first["final_stale"]
    assert second["action"] == "(No action yet.)"
    assert (directory / "script.json").is_file()


def test_pieces_are_listed_newest_first(world):
    names = [story.create_piece(world, title) for title in ("First", "Second", "Third")]
    assert story.list_pieces(world) == names[::-1]
    story.set_settings(world, names[0], aspect_ratio="portrait")
    assert story.list_pieces(world)[-1] == names[0]
    assert story.set_settings(world, names[0], piece_type="still")["type"] == "still"
    with pytest.raises(ValueError):
        story.set_settings(world, names[0], piece_type="poster")


def test_frame_prompts_say_what_the_frame_is_for():
    scene = {"heading": "INT. KITCHEN - DAY", "summary": "The whole scene."}
    shot = {"action": "Mara in the door, scared."}
    still = story.frame_description(scene, shot, ["mara (character)"], "still")
    assert "Mara in the door, scared." in still and "one finished picture" in still and "The whole scene" not in still
    assert "key frame" in story.frame_description(scene, shot, [], "video")


def test_cast_lines_describe_only_assets_without_an_image():
    from app.routers.story import _cast_line
    assets = {"mara": {"name": "mara", "description": "A girl.", "variations": []}}
    assert _cast_line(assets, "mara", "character", has_image=True) == "mara (character)"
    assert _cast_line(assets, "mara", "character", has_image=False) == "mara (character): A girl."
