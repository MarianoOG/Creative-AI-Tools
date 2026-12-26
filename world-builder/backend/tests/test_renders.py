"""What each render is sent, in which order, and how the queue behaves."""

import base64
import threading

import httpx
import pytest
from conftest import SCRIPT, finish, jpeg, render, shots

from app import actions, checks, runware, worlds

MARA = {"kind": "asset", "id": "mara", "asset_type": "character"}
KITCHEN = {"kind": "asset", "id": "kitchen", "asset_type": "location"}


REAL_JEV = checks.ask_jev  # every test gets a fake one


def references(task: dict) -> list:
    return task.get("inputs", {}).get("referenceImages", [])


def test_every_model_is_sent_its_sizes_and_settings(world, sent):
    expected = {
        "nano-banana": ("google:nano-banana@2.1", (3168, 1344), {"thinkingLevel": "high"}),
        "nano-banana-3": ("google:gemini-nano-banana@3", (3061, 1312), {"thinkingLevel": "high"}),
        "gpt-image-sunburst": ("openai:gpt-image@2.6-sunburst", (3072, 1024), {"quality": "high"}),
        "gpt-image-flare": ("openai:gpt-image@2.6-flare", (3072, 1024), {"quality": "high"}),
        "flux-3-klein": ("bfl:flux@3-image-klein", (3072, 1024), None),
    }
    for model, (air, size, settings) in expected.items():
        render(world, MARA, image_model=model)
        task = sent[-1]
        assert (task["model"], (task["width"], task["height"]), task.get("settings")) == (air, size, settings)
    assert "close-up detail of the face" in sent[0]["positivePrompt"] and "Flat ink." in sent[0]["positivePrompt"]


def test_a_character_is_checked_before_it_is_drawn(world, monkeypatch):
    monkeypatch.setattr(checks, "ask_jev", lambda state, questions: {
        what: float("Older" in state["text"] if what == "resized" else "cm" in state["text"] or "eight" not in what)
        for what in questions})
    assert actions.check_character(world, "mara") == ["Height"]
    assert actions.check_character(world, "mara", "A scarf.") == ["Height"]
    assert actions.check_character(world, "mara", "Older.") == ["Height", "New height"]
    actions.edit_asset(world, "character", "mara", "A girl, 140 cm tall.")
    assert actions.check_character(world, "mara", "Older, 165 cm.") == []


def test_a_check_that_cannot_be_reached_says_so(world, monkeypatch):
    def slow(*args, **kwargs):
        raise httpx.ReadTimeout("The read operation timed out")
    monkeypatch.setattr(checks, "ask_jev", REAL_JEV)
    monkeypatch.setattr(checks.httpx, "post", slow)
    with pytest.raises(RuntimeError, match="Jev did not answer"):
        actions.check_character(world, "mara")


def test_a_frame_is_refused_when_its_model_cannot_take_every_design(world, sent):
    """The images over the limit were left out, and the prompt still named them."""
    names = [f"extra_{number}" for number in range(5)]
    for name in names:
        actions.create_asset(world, "character", name, "A sailor.")
    render(world, *({"kind": "asset", "asset_type": "character", "id": name} for name in names))
    piece = actions.create_piece(world, "Crowd", text=SCRIPT)
    shot = shots(world, piece)[0]["id"]
    actions.edit_piece(world, piece, shots=[{"id": shot, "characters": names}], image_model="flux-3-klein")
    before = len(sent)
    with pytest.raises(ValueError, match="at most 4 reference images; shot 1.1 has 5"):
        render(world, {"kind": "frame", "id": shot}, piece=piece)
    assert len(sent) == before
    actions.edit_piece(world, piece, image_model="nano-banana")
    assert render(world, {"kind": "frame", "id": shot}, piece=piece)[0]["error"] is None


def test_a_location_starts_as_a_panorama_and_its_variations_follow_it(world, sent):
    render(world, KITCHEN | {"variation": "ignored"})
    kitchen = actions.view_world(world)["assets"][1]
    assert kitchen["preferred"] == "panorama" and "3:1" in sent[0]["positivePrompt"]
    with pytest.raises(ValueError, match="what is different"):
        render(world, KITCHEN | {"variation": "night"})
    render(world, KITCHEN | {"variation": "night", "change": "After dusk."})
    assert len(references(sent[1])) == 1 and "After dusk." in sent[1]["positivePrompt"]


def test_regenerating_a_whole_asset_draws_the_preferred_image_first(world, sent):
    render(world, MARA)
    render(world, MARA | {"variation": "older", "change": "Grey hair."})
    sent.clear()
    render(world, MARA | {"variation": "older"}, MARA)
    assert [len(references(task)) for task in sent] == [0, 1]
    assert "Grey hair." in sent[1]["positivePrompt"]


def test_what_waits_for_a_failed_image_is_not_rendered(world, monkeypatch):
    def fail(task):
        raise RuntimeError("no credit")
    monkeypatch.setattr(runware, "_send", fail)
    results = render(world, MARA, MARA | {"variation": "older", "change": "Grey."})
    assert {job["error"] for job in results} == {
        "no credit", "not rendered, because the image it is drawn from failed"}
    assert actions.view_world(world)["assets"][0]["variations"] == []


def test_references_reach_the_render_and_stay_with_the_image(world, sent):
    image = base64.b64encode(jpeg()).decode()
    first = actions.add_reference(world, "character", "mara", image)
    extra = actions.add_reference(world, "character", "mara", image)
    actions.remove_reference(world, "character", "mara", extra)
    render(world, MARA)
    assert len(references(sent[0])) == 1
    assert [ref["name"] for ref in actions.view_world(world)["assets"][0]["references"]] == [first]
    loose = actions.add_reference(world, "character", "mara", image, attach=False)
    render(world, MARA | {"variation": "older", "change": "Grey.", "references": [loose]})
    assert len(references(sent[1])) == 2  # the preferred image, then its own
    with pytest.raises(ValueError, match="not an image"):
        actions.add_reference(world, "character", "mara", "bm90IGFuIGltYWdl")
    for _ in range(runware.MAX_UPLOADS - 1):
        actions.add_reference(world, "character", "mara", image)
    with pytest.raises(ValueError, match="at most"):
        actions.add_reference(world, "character", "mara", image)


def test_a_frame_is_sent_the_designs_of_what_is_in_it(world, piece, sent):
    render(world, MARA, KITCHEN)
    actions.check_piece(world, piece)
    first, second = (shot["id"] for shot in shots(world, piece))
    actions.edit_piece(world, piece, shots=[{"id": first, "objects": ["lantern"]}], aspect_ratio="portrait")
    sent.clear()
    render(world, {"kind": "frame", "id": first}, piece=piece)
    prompt = sent[0]["positivePrompt"]
    assert len(references(sent[0])) == 2 and sent[0]["width"] < sent[0]["height"]
    assert "lantern (object): A lantern." in prompt and "A girl." not in prompt  # only what no image shows


def test_a_clip_needs_a_check_and_is_sent_its_designs_and_key_frames(world, piece, sent):
    render(world, MARA)
    with pytest.raises(ValueError, match="Check this clip first"):
        render(world, {"kind": "clip", "id": "piece"}, piece=piece)
    clip = finish(world, piece)["clips"][0]
    task = sent[-1]
    assert (task["model"], task["duration"], task["width"]) == ("sandai:magi@2", 10, 1920)
    labels = [ref["label"] for ref in clip["references"]]
    assert labels[0] == "mara (character design)" and labels[1].startswith("key frame of shot 1.1: Mara walks in")
    assert len(references(task)) == len(labels) == 3 and f"Image 1: {labels[0]}" in task["positivePrompt"]
    assert "Hello?" not in task["positivePrompt"] and "no voices" in task["positivePrompt"]
    assert clip["next_steps"][-1].startswith("Create the missing") or clip["video"] == "current"
    assert actions.read_costs(world)[0]["usd"] == 0.8 and actions.read_costs(world)[0]["estimated"]


def test_a_clip_is_4_to_30_seconds_and_takes_10_references(world, piece):
    for seconds in (3, 31):
        with pytest.raises(ValueError, match="4 to 30"):
            actions.edit_piece(world, piece, clips=[{"id": "piece", "seconds": seconds}])
    names = [actions.create_asset(world, "object", f"thing {number}", "A thing.") for number in range(11)]
    render(world, *({"kind": "asset", "id": name, "asset_type": "object"} for name in names))
    actions.edit_piece(world, piece, shots=[{"id": shots(world, piece)[0]["id"], "objects": names}])
    actions.check_piece(world, piece)
    with pytest.raises(ValueError, match="at most 10"):
        render(world, {"kind": "clip", "id": "piece"}, piece=piece)


def test_the_same_thing_never_renders_twice_at_once(world, monkeypatch):
    go, started = threading.Event(), threading.Event()
    send = runware._send

    def slow(task):
        started.set()
        go.wait(5)
        return send(task)
    monkeypatch.setattr(runware, "_send", slow)
    targets = [actions.Target(**MARA)]
    actions.generate(world, targets)
    started.wait(5)
    try:
        assert actions.render_status(world)["rendering"][0]["what"] == "mara (original)"
        for refused in (lambda: actions.generate(world, targets), lambda: actions.remove(world),
                        lambda: actions.edit_world(world, new_name="x"),
                        lambda: actions.remove_reference(world, "character", "mara", "x")):
            with pytest.raises(ValueError, match="rendering"):
                refused()
    finally:
        go.set()


def test_nothing_starts_over_the_budget_or_without_a_style(world, sent):
    price = actions.view_world(world)["image_prices"]["nano-banana"]
    with pytest.raises(ValueError, match="over the budget"):
        render(world, MARA, KITCHEN, budget_usd=price)
    worlds.edit_world(world, style="")
    with pytest.raises(ValueError, match="no style"):
        render(world, MARA)
    assert sent == []


def test_prices_become_the_average_of_what_was_paid(world):
    render(world, MARA)
    view = actions.view_world(world)
    assert view["image_prices"]["nano-banana"] == view["spent_usd"] == 0.05


def test_a_provider_s_refusal_names_the_key(monkeypatch):
    class Refused:
        status_code, text = 401, "unauthorized"
    monkeypatch.setattr(checks.httpx, "post", lambda *args, **kwargs: Refused())
    with pytest.raises(RuntimeError, match="JEV_API_KEY"):
        checks._ask("Jev", "https://example.com", {})
