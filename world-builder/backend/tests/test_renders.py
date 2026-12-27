"""What each render is sent, in which order, and how the queue behaves."""

import base64
import threading

import httpx
import pytest
from conftest import SCRIPT, finish, jpeg, render, shots, vary

from app import actions, checks, runware, worlds

MARA = {"kind": "asset", "id": "mara", "asset_type": "character"}
KITCHEN = {"kind": "asset", "id": "kitchen", "asset_type": "location"}


REAL_JEV = checks.ask_jev  # every test gets a fake one


def references(task: dict) -> list:
    return task.get("inputs", {}).get("referenceImages", [])


def test_every_model_is_sent_its_sizes_and_settings(world, sent):
    expected = {
        "gpt-image-sunburst": ("openai:gpt-image@2.6-sunburst", (3072, 1024), {"quality": "high"}),
        "flux-3": ("bfl:flux@3-image", (3136, 1344), None),
        "nano-banana-3": ("google:gemini-nano-banana@3", (3061, 1312), {"thinkingLevel": "high"}),
    }
    assert set(expected) == set(runware.MODELS)
    for model, (air, size, settings) in expected.items():
        render(world, MARA, image_model=model)
        task = sent[-1]
        assert (task["model"], (task["width"], task["height"]), task.get("settings")) == (air, size, settings)
    assert "close-up detail of the face" in sent[0]["positivePrompt"] and "Flat ink." in sent[0]["positivePrompt"]


def test_a_character_is_checked_before_it_is_drawn(monkeypatch):
    monkeypatch.setattr(checks, "ask_jev", lambda state, questions: {
        what: float("cm" in state["text"] or what != "Height") for what in questions})
    assert actions.check_character("A girl.") == ["Height"]
    assert actions.check_character("A girl, 140 cm tall.") == []


def test_a_check_that_cannot_be_reached_says_so(monkeypatch):
    def slow(*args, **kwargs):
        raise httpx.ReadTimeout("The read operation timed out")
    monkeypatch.setattr(checks, "ask_jev", REAL_JEV)
    monkeypatch.setattr(checks.httpx, "post", slow)
    with pytest.raises(RuntimeError, match="Jev did not answer"):
        actions.check_character("A girl.")


def test_a_frame_is_refused_when_its_model_cannot_take_every_design(world, sent, monkeypatch):
    """The images over the limit were left out, and the prompt still named them."""
    names = [f"extra_{number}" for number in range(5)]
    for name in names:
        actions.create_asset(world, "character", name, "A sailor.")
    render(world, *({"kind": "asset", "asset_type": "character", "id": name} for name in names))
    piece = actions.create_piece(world, "Crowd", text=SCRIPT)
    shot = shots(world, piece)[0]["id"]
    actions.edit_piece(world, piece, shots=[{"id": shot, "characters": names}])
    most = runware.MODELS[runware.DEFAULT_MODEL]["max_references"]
    monkeypatch.setitem(runware.MODELS[runware.DEFAULT_MODEL], "max_references", 4)
    before = len(sent)
    with pytest.raises(ValueError, match="at most 4 reference images; shot 1.1 has 5"):
        render(world, {"kind": "frame", "id": shot}, piece=piece)
    assert len(sent) == before
    monkeypatch.setitem(runware.MODELS[runware.DEFAULT_MODEL], "max_references", most)
    assert render(world, {"kind": "frame", "id": shot}, piece=piece)[0]["error"] is None


def test_a_location_starts_as_a_panorama_and_its_variations_follow_it(world, sent):
    render(world, KITCHEN)
    assert "Wide panoramic view" in sent[0]["positivePrompt"]
    render(world, vary(world, "night", "A kitchen after dusk.", "kitchen", "location"))
    assert len(references(sent[1])) == 1 and "A kitchen after dusk." in sent[1]["positivePrompt"]
    assert "Keep the same wide 3:1" in sent[1]["positivePrompt"]


def test_a_variation_is_drawn_after_the_one_it_is_based_on(world, sent):
    older = vary(world)
    actions.create_asset(world, "character", "mara", "A woman in a coat.", "coat", based_on="older")
    with pytest.raises(ValueError, match=r"drawn from mara \(original\), which has no image yet"):
        render(world, older)
    assert sent == []
    render(world, MARA | {"variation": "coat"}, older, MARA)
    assert [len(references(task)) for task in sent] == [0, 1, 1]
    prompts = [task["positivePrompt"] for task in sent]
    assert ["A girl." in prompt for prompt in prompts] == [True, False, False]  # each has its whole description
    assert "A woman, grey hair." in prompts[1] and "A woman in a coat." in prompts[2]
    assert "established design" in prompts[1] and "established design" not in prompts[0]


def test_a_variation_keeps_its_design_when_the_one_it_is_drawn_from_is_deleted(world, sent):
    older = vary(world)
    render(world, MARA, older)
    actions.remove(world, kind="character", name="mara", variation="original")
    kept = actions.view_world(world)["assets"][0]["variations"][0]
    assert kept["based_on"] is None and kept["design"]["media"] and kept["references"] == []
    render(world, older)
    assert references(sent[2]) == references(sent[1]) != []
    assert "established design" in sent[2]["positivePrompt"]
    image = base64.b64encode(jpeg()).decode()
    for _ in range(runware.MAX_UPLOADS - 1):
        actions.add_reference(world, "character", "mara", image)
    with pytest.raises(ValueError, match="at most 9"):
        actions.add_reference(world, "character", "mara", image)
    actions.remove_reference(world, "character", "mara", kept["design"]["name"])
    now = actions.view_world(world)["assets"][0]["variations"][0]
    assert now["design"] is None and len(now["references"]) == 9


def test_deleting_a_variation_without_an_image_passes_on_what_it_was_drawn_from(world, sent):
    vary(world)
    actions.create_asset(world, "character", "mara", "A woman in a coat.", "coat", based_on="older")
    actions.remove(world, kind="character", name="mara", variation="older")
    coat = worlds.find_variation(worlds.find_asset(worlds.read_world(world), "character", "mara"), "coat")
    assert (coat["based_on"], coat["design"]) == ("original", None)


def test_an_edit_made_while_an_image_renders_is_kept(world, monkeypatch):
    go, send = threading.Event(), runware._send
    monkeypatch.setattr(runware, "_send", lambda task: go.wait(5) and send(task))
    actions.generate(world, [actions.Target(**MARA)])
    actions.edit_asset(world, "character", "mara", description="A tall girl.")
    reference = actions.add_reference(world, "character", "mara", base64.b64encode(jpeg()).decode())
    go.set()
    while actions.render_status(world)["rendering"]:
        pass
    mara = actions.view_world(world)["assets"][0]["variations"][0]
    assert mara["media"] and mara["description"] == "A tall girl." and mara["references"][0]["name"] == reference


def test_what_waits_for_a_failed_image_is_not_rendered(world, monkeypatch):
    def fail(task):
        raise RuntimeError("no credit")
    monkeypatch.setattr(runware, "_send", fail)
    results = render(world, MARA, vary(world))
    assert {job["error"] for job in results} == {
        "no credit", "not rendered, because the image it is drawn from failed"}
    assert [item["media"] for item in actions.view_world(world)["assets"][0]["variations"]] == [None, None]


def test_references_reach_the_render_and_stay_with_the_image(world, sent):
    image = base64.b64encode(jpeg()).decode()
    first = actions.add_reference(world, "character", "mara", image)
    extra = actions.add_reference(world, "character", "mara", image)
    actions.remove_reference(world, "character", "mara", extra)
    render(world, MARA)
    assert len(references(sent[0])) == 1
    assert [ref["name"] for ref in actions.view_world(world)["assets"][0]["variations"][0]["references"]] == [first]
    older = vary(world)
    actions.add_reference(world, "character", "mara", image, "older")
    render(world, older)
    assert len(references(sent[1])) == 2  # the image it is based on, then its own
    with pytest.raises(ValueError, match="not an image"):
        actions.add_reference(world, "character", "mara", "bm90IGFuIGltYWdl")
    for _ in range(runware.MAX_UPLOADS - 1):
        actions.add_reference(world, "character", "mara", image)
    for _ in range(runware.MAX_UPLOADS - 2):
        actions.add_reference(world, "character", "mara", image, "older")
    for variation, limit in (("original", 10), ("older", 9)):
        with pytest.raises(ValueError, match=f"at most {limit}"):
            actions.add_reference(world, "character", "mara", image, variation)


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
    names = [actions.create_asset(world, "object", f"thing {number}", "A thing.")["name"] for number in range(11)]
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
                        lambda: actions.edit_world(world, new_name="x")):
            with pytest.raises(ValueError, match="rendering"):
                refused()
    finally:
        go.set()


def test_nothing_starts_over_the_budget_or_without_a_style(world, sent):
    price = actions.view_world(world)["image_prices"][runware.DEFAULT_MODEL]
    with pytest.raises(ValueError, match="over the budget"):
        render(world, MARA, KITCHEN, budget_usd=price)
    worlds.edit_world(world, style="")
    with pytest.raises(ValueError, match="no style"):
        render(world, MARA)
    assert sent == []


def test_prices_become_the_average_of_what_was_paid(world):
    render(world, MARA)
    view = actions.view_world(world)
    assert view["image_prices"][runware.DEFAULT_MODEL] == view["spent_usd"] == 0.05


def test_a_provider_s_refusal_names_the_key(monkeypatch):
    class Refused:
        status_code, text = 401, "unauthorized"
    monkeypatch.setattr(checks.httpx, "post", lambda *args, **kwargs: Refused())
    with pytest.raises(RuntimeError, match="JEV_API_KEY"):
        checks._ask("Jev", "https://example.com", {})
