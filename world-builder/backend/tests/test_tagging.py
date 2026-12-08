"""Tags and readiness questions from Jev's yes/no answers (the API is faked)."""

from app.assets import tagging

WORLD = {
    "characters": [{"name": "mara", "description": "A girl.",
                    "variations": [{"name": "young"}, {"name": "older"}]},
                   {"name": "tom", "description": "A boy.", "variations": []}],
    "locations": [{"name": "kitchen", "description": "A kitchen."}, {"name": "garden", "description": ""}],
    "objects": [{"name": "lantern", "description": "A lantern."}],
}


def scenes(tag_b=True):
    return [{"key": "s1", "heading": "INT. KITCHEN - DAY", "summary": "", "tag": True, "shots": [
        {"key": "a", "action": "Close on the older Mara, smiling. She lifts the lantern.", "dialogue": "",
         "characters": [], "tag": True},
        {"key": "b", "action": "Wide shot of the empty room.", "dialogue": "", "characters": [], "tag": tag_b},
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
                seen = state["shot"].startswith("Close") and name in ("characters_0", "objects_0")
                answers[name] = {"type": "noul", "noul": 0.9 if seen else 0.1}
        return answers
    return post


def test_a_clip_is_tagged_and_asked_its_questions_once(monkeypatch):
    sent = []
    monkeypatch.setattr(tagging, "_post", fake_post(sent))
    result = tagging.check(WORLD, scenes(), "the whole clip", "video")
    assert len(sent) == 4  # the scene's location, each shot's tags, then the clip's questions
    clip_request = next(r for r in sent if r["state"].get("text") == "the whole clip")
    assert len(clip_request["questions"]) == len(tagging.CLIP_CHECKS)
    assert result["scenes"] == {"s1": ["kitchen"]}
    a, b = result["shots"]["a"], result["shots"]["b"]
    assert a == {"chars": ["mara:older"], "objs": ["lantern"]} and b == {"chars": [], "objs": []}
    assert result["missing"] == ["What happens", "Camera"]


def test_a_still_scene_asks_each_shot_and_skips_hand_tagged_shots(monkeypatch):
    sent = []
    monkeypatch.setattr(tagging, "_post", fake_post(sent))
    result = tagging.check(WORLD, scenes(tag_b=False), "", "still")
    assert len(sent) == 4  # the scene's location, shot a's tags, and each shot's picture questions
    a, b = result["shots"]["a"], result["shots"]["b"]
    assert a["chars"] == ["mara:older"] and a["missing"] == ["Camera angle", "Emotion"]
    # No character, no dialogue: emotion is not asked of shot b; its tags were set by hand, so not asked either.
    assert b == {"missing": ["Camera angle"]} and result["missing"] == []
    shot_questions = next(r["questions"] for r in sent if "characters_0" in r["questions"])
    assert "characters_0_variation" in shot_questions and "characters_1_variation" not in shot_questions


def test_a_refused_key_says_which_key(monkeypatch):
    import httpx

    class Refused:
        status_code, text = 401, "unauthorized"

    monkeypatch.setattr(httpx, "post", lambda *args, **kwargs: Refused())
    try:
        tagging._post({"state": "x", "questions": {}})
    except RuntimeError as exc:
        assert "JEV_API_KEY" in str(exc)
    else:
        raise AssertionError("a refused key must raise")
