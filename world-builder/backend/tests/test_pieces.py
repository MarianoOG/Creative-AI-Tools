"""Pieces: writing, checking, and what makes a frame, a clip or a check out of date."""

import json

import pytest
from conftest import SCRIPT, finish, jpeg, render, shots

from app import actions, checks, pieces, worlds
from app.files import WORLDS_DIR


TITLED = "Title: Pilot\n\n" + SCRIPT


def states(world, piece) -> tuple:
    """Of the first frame and the first clip, and whether the clip's check is of its current text."""
    view = actions.view_piece(world, piece)
    return shots(world, piece)[0]["frame"], view["clips"][0]["video"], bool(view["clips"][0]["check"])


def test_a_new_piece_starts_from_its_template(world):
    video = actions.view_piece(world, actions.create_piece(world, "Pilot", "Two\nlines"))
    assert (video["piece"], video["title"], video["synopsis"]) == ("pilot", "Pilot", "Two\nlines")
    assert [clip["title"] for clip in video["clips"]] == ["First clip"] and not video["needs_ids"]
    still = actions.view_piece(world, actions.create_piece(world, "Stills", type="still"))
    assert still["clips"] == [] and still["scenes"]
    with pytest.raises(ValueError, match="already exists"):
        actions.create_piece(world, "Pilot")
    assert [piece["title"] for piece in actions.view_world(world)["pieces"]] == ["Stills", "Pilot"]  # newest first


def test_sections_are_clips_and_a_piece_without_them_is_one(world, piece):
    assert [clip["id"] for clip in actions.view_piece(world, piece)["clips"]] == ["piece"]
    actions.save_script(world, piece, "# One\n\n" + SCRIPT + "\n# Two\n\nEXT. ROOF - DAY\n\nRain.\n\n# Later\n")
    clips = actions.view_piece(world, piece)["clips"]
    assert [(clip["title"], len(clip["shots"])) for clip in clips] == [("One", 2), ("Two", 1), ("Later", 0)]
    assert "Write the clip" in clips[2]["next_steps"][0]
    actions.save_script(world, piece, "# Uno\n\n" + SCRIPT + "\n# Two\n\nEXT. ROOF - DAY\n\nRain.\n")
    assert [clip["id"] for clip in actions.view_piece(world, piece)["clips"]] == [clip["id"] for clip in clips[:2]]


def test_a_check_tags_the_shots_and_says_what_is_missing(world, piece):
    assert actions.check_piece(world, piece) == []
    view = actions.view_piece(world, piece)
    first, second = shots(world, piece)
    assert view["scenes"][0]["locations"] == ["kitchen"]
    assert (first["characters"], second["objects"]) == (["mara"], ["lantern"])
    check = view["clips"][0]["check"]
    assert check["text_leaves_out"] == ["Camera"] and check["missing_assets"][0]["name"] == "kettle"
    steps = " ".join(view["clips"][0]["next_steps"])
    assert "Generate an image for mara, kitchen, lantern" in steps and "missing assets (kettle)" in steps


def test_a_check_only_adds_tags_and_leaves_hand_made_ones(world, piece, jev):
    first, second = shots(world, piece)
    scene = actions.view_piece(world, piece)["scenes"][0]
    actions.edit_piece(world, piece, shots=[{"id": first["id"], "characters": [], "objects": ["lantern"]}],
                       scenes=[{"id": scene["id"], "locations": []}])
    actions.check_piece(world, piece)
    first, second = shots(world, piece)
    assert first["characters"] == [] and first["objects"] == ["lantern"] and second["objects"] == ["lantern"]
    assert actions.view_piece(world, piece)["scenes"][0]["locations"] == []
    assert not any("location" in questions for questions in jev["asked"])


def test_a_check_picks_the_variation_the_text_asks_for(world, piece):
    render(world, {"kind": "asset", "id": "mara", "asset_type": "character"})
    render(world, {"kind": "asset", "id": "mara", "asset_type": "character", "variation": "older", "change": "Grey."})
    actions.save_script(world, piece, SCRIPT.replace("Mara walks", "The older Mara walks"))
    actions.check_piece(world, piece)
    assert shots(world, piece)[0]["characters"] == ["mara:older"]


def test_half_a_check_is_kept_and_a_whole_failure_is_reported(world, piece, jev, monkeypatch):
    jev["error"] = "no credit"
    assert "no credit" in actions.check_piece(world, piece)[0]
    check = actions.view_piece(world, piece)["clips"][0]["check"]
    assert check["missing_assets"] and check["text_leaves_out"] is None and "no credit" in check["warnings"][0]

    def fail(*args):
        raise RuntimeError("no quota")
    monkeypatch.setattr(checks, "ask_gemini", fail)
    actions.save_script(world, piece, SCRIPT + "\nShe sits.\n")
    assert "no quota" in actions.check_piece(world, piece)[0]
    assert actions.view_piece(world, piece)["clips"][0]["check"] is None


def test_a_check_that_half_failed_is_made_again(world, piece, jev):
    """Jev finds the tags: while it is down, a clip would render without any of its references."""
    jev["error"] = "no credit"
    actions.check_piece(world, piece)
    assert "Check this clip again" in actions.view_piece(world, piece)["clips"][0]["next_steps"][0]
    jev["error"] = None
    assert actions.check_piece(world, piece) == []
    assert shots(world, piece)[0]["characters"] == ["mara"]
    asked = len(jev["asked"])
    actions.check_piece(world, piece)
    assert len(jev["asked"]) == asked  # a whole one is not


def test_a_check_is_made_again_once_what_was_missing_exists(world, piece):
    actions.check_piece(world, piece)
    actions.create_asset(world, "object", "kettle", "A kettle.")
    clip = actions.view_piece(world, piece)["clips"][0]
    assert clip["check"]["missing_assets"] == [] and "kettle" in clip["check"]["again"]
    steps = " ".join(clip["next_steps"])
    assert "Check this clip again" in steps and "Create the missing assets" not in steps


def test_tags_changed_during_a_check_stay_as_the_person_left_them(world, piece, monkeypatch):
    shot, ask = shots(world, piece)[0]["id"], checks.ask_gemini

    def meanwhile(*args):
        actions.edit_piece(world, piece, shots=[{"id": shot, "characters": []}])
        return ask(*args)
    monkeypatch.setattr(checks, "ask_gemini", meanwhile)
    actions.check_piece(world, piece)
    assert shots(world, piece)[0]["characters"] == []


def test_a_still_piece_is_checked_by_scene_and_shot(world):
    piece = actions.create_piece(world, "Stills", type="still", text=SCRIPT)
    assert actions.check_piece(world, piece) == []
    view = actions.view_piece(world, piece)
    assert view["scenes"][0]["check"]["missing_assets"]
    assert [shot["text_leaves_out"] for shot in shots(world, piece)] == [["Camera angle"], ["Camera angle"]]


def test_what_makes_renders_out_of_date(world, piece):
    finish(world, piece)
    assert states(world, piece) == ("current", "current", True)
    second = shots(world, piece)[1]["id"]
    for change, back, expected in (
        ({"aspect_ratio": "portrait"}, {"aspect_ratio": "landscape"}, ("out of date", "out of date", True)),
        ({"clips": [{"id": "piece", "seconds": 20}]}, {"clips": [{"id": "piece", "seconds": 10}]},
         ("current", "out of date", True)),
        ({"shots": [{"id": second, "keyframe": False}]}, {"shots": [{"id": second, "keyframe": True}]},
         ("current", "out of date", True)),
    ):
        actions.edit_piece(world, piece, **change)
        assert states(world, piece) == expected, change
        actions.edit_piece(world, piece, **back)
        assert states(world, piece) == ("current", "current", True), back
    actions.save_script(world, piece, TITLED.replace("Hello?", "Anyone?"))
    assert states(world, piece) == ("current", "current", False)  # dialogue is checked, but not drawn
    actions.save_script(world, piece, TITLED.replace("walks", "runs"))
    assert states(world, piece) == ("out of date", "out of date", False)
    render(world, {"kind": "asset", "id": "mara", "asset_type": "character"})
    actions.save_script(world, piece, TITLED)
    assert states(world, piece) == ("current", "out of date", True)  # a new design changes what the clip is sent


def test_a_clip_without_key_frames_follows_the_aspect_ratio(world, piece):
    actions.check_piece(world, piece)
    render(world, {"kind": "clip", "id": "piece"}, piece=piece)
    assert states(world, piece)[1] == "current"
    actions.edit_piece(world, piece, aspect_ratio="portrait")
    assert states(world, piece)[1] == "out of date"
    actions.edit_piece(world, piece, aspect_ratio="landscape")
    assert states(world, piece)[1] == "current"


def test_a_new_scene_leaves_the_other_clips_as_they_are(world):
    """It gives later shots a new number, which is in the label of their key frames and in nothing that is filmed."""
    second = "# Two\n\nEXT. PIER - NIGHT\n\nBoats rock on black water.\n"
    script = "# One\n\nINT. KITCHEN - DAY\n\nMara walks in.\n\n" + second
    piece = actions.create_piece(world, "Two clips", text=script)
    actions.check_piece(world, piece)
    render(world, *({"kind": "frame", "id": shot["id"]} for shot in shots(world, piece)), piece=piece)
    clips = [clip["id"] for clip in actions.view_piece(world, piece)["clips"]]
    render(world, *({"kind": "clip", "id": clip} for clip in clips), piece=piece)
    actions.save_script(world, piece, script.replace(second, "INT. HALL - DAY\n\nA long empty hallway.\n\n" + second))
    view = actions.view_piece(world, piece)
    assert shots(world, piece)[-1]["number"] == "3.1"
    assert [clip["id"] for clip in view["clips"]] == clips
    assert [clip["video"] for clip in view["clips"]] == ["out of date", "current"]


def test_saving_says_what_it_would_change_and_versions_undo_it(world, piece):
    finish(world, piece)
    text = TITLED.split("Close on")[0]
    preview = actions.preview_script(world, piece, text)
    assert preview["changes"]["frames_removed"] == 1 and preview["elements"]
    assert len(shots(world, piece)) == 2  # nothing written
    actions.save_script(world, piece, text)
    view = actions.view_piece(world, piece)
    assert len(view["unlinked"]) == 1
    version = view["versions"][0]["name"]
    assert actions.read_version(world, piece, version) == TITLED
    actions.restore_version(world, piece, version)
    assert states(world, piece) == ("current", "current", True)


def test_a_file_edited_elsewhere_gets_its_ids(world, piece):
    file = WORLDS_DIR / world / "pieces" / piece / "script.fountain"
    file.write_text(file.read_text() + "\nA cat jumps.\n")
    assert actions.view_piece(world, piece)["needs_ids"] == 1
    actions.reprocess(world, piece)
    assert actions.view_piece(world, piece)["needs_ids"] == 0


def test_renaming_an_asset_keeps_everything_current(world, piece):
    finish(world, piece)
    assert actions.edit_asset(world, "character", "mara", new_name="Mara Jones") == "mara_jones"
    actions.edit_asset(world, "location", "kitchen", new_name="galley")
    first = shots(world, piece)[0]
    assert first["characters"] == ["mara_jones"] and first["dialogue"][0]["cue"] == "MARA JONES"
    assert states(world, piece) == ("current", "current", True)


def test_deleting_an_asset_or_variation_updates_the_scripts(world, piece):
    for variation in (None, "older"):
        render(world, {"kind": "asset", "id": "mara", "asset_type": "character", "variation": variation})
    first = shots(world, piece)[0]["id"]
    actions.edit_piece(world, piece, shots=[{"id": first, "characters": ["mara:older"]}])
    mara = actions.view_world(world)["assets"][0]
    assert mara["used_in"] == {"count": 1, "pieces": ["Pilot"]} == mara["variations"][1]["used_in"]
    actions.remove(world, kind="character", name="mara", variation="older")
    assert shots(world, piece)[0]["characters"] == ["mara"]
    actions.remove(world, kind="character", name="mara")
    view = actions.view_piece(world, piece)
    assert shots(world, piece)[0]["characters"] == [] and "MARA speaks but" in view["problems"][0]["message"]


def test_names_saved_before_accents_were_kept_are_still_found(world, monkeypatch):
    """``María`` used to be saved as ``mar_a``: that asset must not become a stranger, or be made twice."""
    with worlds.changing(world) as data:
        data["characters"].append({"name": "mar_a", "description": "A girl."})
    piece = actions.create_piece(world, "Uno", text="INT. COCINA - DÍA\n\nMaría entra.\n\nMARÍA\n¿Hola?\n")
    actions.edit_piece(world, piece, shots=[{"id": shots(world, piece)[0]["id"], "characters": ["mar_a"]}])
    assert actions.view_piece(world, piece)["problems"] == []
    with pytest.raises(ValueError, match="already exists"):
        actions.create_asset(world, "character", "María", "A girl.")
    answer = {"missing_assets": [{"type": "character", "name": "María", "description": "A girl."}],
              "build_elsewhere": []}
    assert checks.clean_answer(worlds.read_world(world), answer)["missing_assets"] == []
    actions.edit_asset(world, "character", "mar_a", new_name="Marta")
    assert "\nMARTA\n" in actions.view_piece(world, piece)["script"]
    assert shots(world, piece)[0]["characters"] == ["marta"]


def test_tags_the_world_does_not_have_are_listed(world, piece):
    first = shots(world, piece)[0]["id"]
    actions.edit_piece(world, piece, shots=[{"id": first, "objects": ["ghost"]}])
    assert actions.view_piece(world, piece)["unknown_tags"] == [
        {"id": first, "label": "shot 1.1", "list": "objects", "name": "ghost"}]


def test_files_from_an_earlier_version_still_read_as_current(world, piece):
    """These hashes are on disk in real worlds: when they change, everything made before reads as out of date."""
    folder = WORLDS_DIR / world / "pieces" / piece
    (folder / "script.fountain").write_text("INT. KITCHEN - DAY [[wb: id=s1]]\n\nMara walks in. [[wb: id=a1; "
                                            "chars=mara]]\n\nMARA\nHello?\n")
    for name in ("shots/f.jpg", "clips/v.mp4"):
        (folder / name).parent.mkdir(exist_ok=True)
        (folder / name).write_bytes(jpeg())
    path = f"assets/{world}/pieces/{piece}/shots/f.jpg"
    silent = "INT. KITCHEN - DAY\n\nMara walks in."
    text = silent + "\n\nMARA\nHello?"
    (folder / "piece.json").write_text(json.dumps({
        "shots": {"a1": {"final": "shots/f.jpg", "final_hash": pieces._hash(
            ["INT. KITCHEN - DAY", "", [], "Mara walks in.", ["mara"], []])}},
        "clips": {"piece": {
            "video": "clips/v.mp4",
            "video_hash": pieces._hash([silent, 10, [("key frame of shot 1.1: Mara walks in.", path)]]),
            "check": {"hash": pieces._hash(["video", text, list(checks.CLIP_CHECKS)]), "missing": [], "assets": None}}},
    }))
    assert pieces._hash(["a", 1]) == "f36d984992eeef18"
    assert states(world, piece) == ("current", "current", True)
