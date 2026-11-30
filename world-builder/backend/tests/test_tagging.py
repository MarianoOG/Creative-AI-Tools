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
    {"key": "a", "action": "Close on the older Mara, smiling. She lifts the lantern.", "dialogue": ""},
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
                answers[name] = {"type": "noul", "noul": 0.9 if name in ("check_0", "check_3") else 0.1}
            else:  # characters and objects: only in shot a, and only mara and the lantern
                seen = state["shot"].startswith("Close") and name in ("characters_0", "objects_0")
                answers[name] = {"type": "noul", "noul": 0.9 if seen else 0.1}
        return answers
    return post


def test_tags_and_checklist(monkeypatch):
    sent = []
    monkeypatch.setattr(tagging, "_post", fake_post(sent))
    result = tagging.tag(WORLD, SCENES)
    assert len(sent) == 3  # one scene, two shots
    assert result["scenes"] == {"s1": ["kitchen"]}
    a, b = result["shots"]["a"], result["shots"]["b"]
    assert a["chars"] == ["mara:older"] and a["objs"] == ["lantern"]
    assert b["chars"] == [] and b["objs"] == []
    everything_but_framing_and_who = [item for i, item in enumerate(tagging.CHECKLIST) if i not in (0, 3)]
    assert a["missing"] == everything_but_framing_and_who
    # No character and no dialogue: emotion is not asked of shot b.
    assert b["missing"] == [item for item in everything_but_framing_and_who if item != "Emotion or delivery"]


def test_variation_question_only_for_assets_with_several(monkeypatch):
    sent = []
    monkeypatch.setattr(tagging, "_post", fake_post(sent))
    tagging.tag(WORLD, SCENES)
    shot_questions = sent[1]["questions"]
    assert "characters_0_variation" in shot_questions and "characters_1_variation" not in shot_questions
    assert len([q for q in shot_questions if q.startswith("check_")]) == len(tagging.CHECKLIST) == 8


def test_no_key_fails_clearly(monkeypatch):
    monkeypatch.delenv("JEV_API_KEY", raising=False)
    try:
        tagging._post({"state": "x", "questions": {}})
    except RuntimeError as exc:
        assert "JEV_API_KEY" in str(exc)
    else:
        raise AssertionError("expected an error")
