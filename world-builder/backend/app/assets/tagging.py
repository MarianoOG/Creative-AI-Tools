"""Tags and checklist with TypeSafe's Jev model (System One API): small yes/no questions, answered in parallel.

For the scenes and shots that changed:

- **tags**: the world's location of each scene (one pick-one question: a scene
  has one location), and its characters and objects in each shot, by asset name
  (``mara`` or ``mara:older``). One yes/no question per character and object, so
  a shot can have any number of them; a pick-one question chooses the variation
  when the text asks for one. The caller only adds these to what is there.
- **checklist**: which of :data:`CHECKLIST` each shot's text does not mention.
  It only says what is missing, never what it should be: the writer decides.

One request per shot (its text in ``state``, all its questions together) and one
per scene that needs locations, sent at the same time. The model is
``TEXT_MODEL`` (pinned, so the yes/no cut-off keeps meaning the same thing),
with the ``JEV_API_KEY`` key. Nothing here writes files.
"""

from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List

TYPESAFE_URL = "https://api.typesafe.ai/v1/systemone"

#: Pinned rather than ``jev-latest``: a new model can move where "yes" starts.
TEXT_MODEL = os.environ.get("JEV_MODEL", "jev-1.14.0")

#: A yes/no answer at or above this counts as yes.
YES = 0.5

#: What every shot is checked for, and the yes/no question asked for each.
#: The model only says which are not mentioned.
CHECKS = {
    "Framing (how wide or close)": "Does the text say how wide or close the shot is (for example wide, medium or close-up)?",
    "Camera angle": "Does the text say the camera angle (for example eye level, low angle, high angle, overhead)?",
    "Camera movement": "Does the text say whether or how the camera moves (for example static, pan, tracking, push in)?",
    "Who or what is in frame": "Does the text say who or what is seen in the shot?",
    "What happens": "Does the text say what happens or what changes during the shot?",
    "Emotion or delivery": "Does the text say how the characters feel, or how they act or deliver their lines?",
    "Sound (ambience or effects)": "Does the text describe any sound in the shot, such as ambience, effects or music?",
    "Cut to the next shot": "Does the text say how the shot ends or how it cuts or transitions to the next one?",
}
CHECKLIST = list(CHECKS)

#: Only asked about a shot with a character in it or a line of dialogue.
_NEEDS_CHARACTERS = {"Emotion or delivery"}

#: The choice that means "no particular variation" (not a valid asset name, so it cannot clash).
_ANY = "-"


def _post(request: Dict) -> Dict[str, Any]:
    """One System One call. Returns ``answers``; raises if the call fails."""
    import httpx

    key = os.environ.get("JEV_API_KEY")
    if not key:
        raise RuntimeError("JEV_API_KEY is not set (see backend/.env)")
    response = httpx.post(TYPESAFE_URL, json={"model": TEXT_MODEL, **request},
                          headers={"Authorization": f"Bearer {key}"}, timeout=60)
    if response.status_code != 200:
        raise RuntimeError(f"Jev answered {response.status_code}: {response.text[:200]}")
    return response.json()["answers"]


def _asset(asset: Dict) -> Dict[str, str]:
    return {"name": asset["name"], "description": asset.get("description", "").strip()[:300]}


def _shot_request(world: Dict, scene: Dict, shot: Dict) -> Dict:
    questions: Dict[str, Dict] = {}
    for i, item in enumerate(CHECKLIST):
        questions[f"check_{i}"] = {"type": "noul", "instructions": CHECKS[item]}
    for folder, kind in (("characters", "character"), ("objects", "object")):
        for i, asset in enumerate(world.get(folder, [])):
            questions[f"{folder}_{i}"] = {
                "type": "noul",
                "instructions": {"question": f"Is this {kind} seen in the shot?", kind: _asset(asset)},
            }
            variations = [v["name"] for v in asset.get("variations", [])]
            if len(variations) > 1:
                criteria = {_ANY: "The text does not ask for a particular version"}
                criteria.update({v: f"The text clearly asks for the {v} version" for v in variations})
                questions[f"{folder}_{i}_variation"] = {
                    "type": "choice",
                    "instructions": f"Which version of {asset['name']} does the shot ask for?",
                    "criteria": criteria,
                }
    state = {"scene": scene["heading"], "scene_summary": scene["summary"] or None,
             "shot": shot["action"], "dialogue": shot["dialogue"] or None}
    return {"state": state, "questions": questions}


def _shot_answer(world: Dict, shot: Dict, answers: Dict) -> Dict[str, Any]:
    tags: Dict[str, List[str]] = {}
    for folder in ("characters", "objects"):
        tags[folder] = []
        for i, asset in enumerate(world.get(folder, [])):
            if answers[f"{folder}_{i}"]["noul"] < YES:
                continue
            variation = answers.get(f"{folder}_{i}_variation", {}).get("choice", _ANY)
            # The preferred variation is the bare name.
            plain = variation in (_ANY, asset.get("preferred"))
            tags[folder].append(asset["name"] if plain else f"{asset['name']}:{variation}")
    has_characters = bool(tags["characters"] or shot["dialogue"])
    missing = [
        item for i, item in enumerate(CHECKLIST)
        if answers[f"check_{i}"]["noul"] < YES and (has_characters or item not in _NEEDS_CHARACTERS)
    ]
    return {"chars": tags["characters"], "objs": tags["objects"], "missing": missing}


def _scene_request(world: Dict, scene: Dict) -> Dict:
    """One pick-one question: the scene's one location, or none of them."""
    criteria = {_ANY: "None of these locations"}
    criteria.update({asset["name"]: asset.get("description", "").strip()[:300] or None
                     for asset in world.get("locations", [])})
    state = {"scene": scene["heading"], "scene_summary": scene["summary"] or None,
             "shots": [shot["action"] for shot in scene["shots"]] or None}
    return {"state": state, "questions": {"location": {
        "type": "choice", "instructions": "Where does this scene happen?", "criteria": criteria}}}


def tag(world: Dict, scenes: List[Dict]) -> Dict[str, Any]:
    """``scenes``: each with ``key``, ``heading``, ``summary``, ``tag`` (whether to tag its locations)
    and ``shots`` (each with ``key``, ``action`` and ``dialogue`` text).

    Returns ``{"scenes": {key: [locations]}, "shots": {key: {"chars", "objs", "missing"}}}``.
    Raises if any call fails.
    """
    jobs = []  # (kind, key, extra, request)
    for scene in scenes:
        if scene["tag"] and world.get("locations"):
            jobs.append(("scene", scene["key"], None, _scene_request(world, scene)))
        for shot in scene["shots"]:
            jobs.append(("shot", shot["key"], shot, _shot_request(world, scene, shot)))
    with ThreadPoolExecutor(max_workers=8) as pool:
        answers = list(pool.map(lambda job: _post(job[3]), jobs))
    result: Dict[str, Any] = {"scenes": {scene["key"]: [] for scene in scenes if scene["tag"]}, "shots": {}}
    for (kind, key, shot, _), answer in zip(jobs, answers):
        if kind == "scene":
            choice = answer["location"]["choice"]
            result["scenes"][key] = [] if choice == _ANY else [choice]
        else:
            result["shots"][key] = _shot_answer(world, shot, answer)
    return result
