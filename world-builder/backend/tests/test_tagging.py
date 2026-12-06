"""Tags and checklist from Jev's yes/no answers (the API is faked)."""

from app.assets import tagging

WORLD = {
    "characters": [{"name": "mara", "description": "A girl.",
                    "variations": [{"name": "young"}, {"name": "older"}]},
                   {"name": "tom", "description": "A boy.", "variations": []}],
    "locations": [{"name": "kitchen", "description": "A kitchen."}, {"name": "garden", "description": ""}],
    "objects": [{"name": "lantern", "description": "A lantern."}],
}

SCENES = [{"key": "s1", "heading": "INT. KITCHEN - DAY", "summary": "", "tag": True, "shots": [
    {"key": "a", "action": "Frame: Close on the older Mara, smiling.\nAnimation: She lifts the lantern.",
     "frame": "Close on the older Mara, smiling.", "animation": "She lifts the lantern.", "dialogue": ""},
    {"key": "b", "action": "Wide shot of the empty room.", "dialogue": ""},
]}]


def fake_post(sent):
    def post(request):
        sent.append(request)
        questions, state = request["questions"], request["state"]
        answers = {}
        for name, question in questions.items():
            if name == "location":
                assert set(question["criteria"]) == {"-", "kitchen", "garden"}
                answers[name] = {"type": "choice", "choice": "kitchen", "confidence": 0.9, "probabilities": {}}
            elif question["type"] == "choice":
                answers[name] = {"type": "choice", "choice": "older", "confidence": 0.9, "probabilities": {}}
            elif name.startswith("check_"):
                answers[name] = {"type": "noul", "noul": 0.9 if name in ("check_0", "check_2") else 0.1}
            else:  # characters and objects: only in shot a, and only mara and the lantern
                seen = state["shot"].startswith("Frame: Close") and name in ("characters_0", "objects_0")
                answers[name] = {"type": "noul", "noul": 0.9 if seen else 0.1}
        return answers
    return post


def test_tags_and_checklist(monkeypatch):
    sent = []
    monkeypatch.setattr(tagging, "_post", fake_post(sent))
    result = tagging.tag(WORLD, SCENES)
    assert len(sent) == 7  # one scene; per shot its tags, its frame checks and its animation checks
    frame_checks = [r for r in sent if isinstance(r["state"], dict) and str(r["state"].get("text", "")).startswith("Close")]
    assert len(frame_checks) == 1 and set(frame_checks[0]["questions"]) == {"check_0", "check_1", "check_2", "check_3"}
    assert result["scenes"] == {"s1": ["kitchen"]}
    a, b = result["shots"]["a"], result["shots"]["b"]
    assert a["chars"] == ["mara:older"] and a["objs"] == ["lantern"]
    assert b["chars"] == [] and b["objs"] == []
    everything_but_framing_and_who = [item for i, item in enumerate(tagging.CHECKLIST) if i not in (0, 2)]
    assert a["missing"] == everything_but_framing_and_who
    # No character and no dialogue: emotion is not asked of shot b.
    assert b["missing"] == [item for item in everything_but_framing_and_who if item != "Emotion"]


def test_variation_question_only_for_assets_with_several(monkeypatch):
    sent = []
    monkeypatch.setattr(tagging, "_post", fake_post(sent))
    tagging.tag(WORLD, SCENES)
    shot_questions = next(r["questions"] for r in sent if "characters_0" in r["questions"])
    assert "characters_0_variation" in shot_questions and "characters_1_variation" not in shot_questions
    assert len(tagging.CHECKLIST) == 8 and tagging.CHECK_GROUPS["Frame"][0] == tagging.CHECKLIST[0]


def test_no_key_fails_clearly(monkeypatch):
    monkeypatch.delenv("JEV_API_KEY", raising=False)
    try:
        tagging._post({"state": "x", "questions": {}})
    except RuntimeError as exc:
        assert "JEV_API_KEY" in str(exc)
    else:
        raise AssertionError("expected an error")



def test_type_is_asked_only_when_classifying(monkeypatch):
    sent = []

    def post(request):
        sent.append(request)
        if "type" in request["questions"]:
            assert set(request["questions"]["type"]["criteria"]) == set(tagging.SHOT_TYPES)
            return {"type": {"type": "choice", "choice": "footage", "confidence": 0.9, "probabilities": {}}}
        return fake_post([])(request)
    monkeypatch.setattr(tagging, "_post", post)
    scenes = [{**SCENES[0], "tag": False, "shots": [
        {**SCENES[0]["shots"][0], "tag": False, "classify": True},
        {**SCENES[0]["shots"][1], "classify": True},
    ]}]
    result = tagging.tag(WORLD, scenes)
    # Shot a: only its type. Shot b: its tags, two checklist groups and its type.
    assert len(sent) == 5
    assert result["shots"]["a"] == {"type": "footage"}
    assert result["shots"]["b"]["type"] == "footage" and "missing" in result["shots"]["b"]
