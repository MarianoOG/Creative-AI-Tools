"""Tags and readiness questions with TypeSafe's Jev model (System One API): small yes/no questions, in parallel.

Only the Check button calls this, on one clip (a video piece) or one scene (a still piece), right before
anything is generated. Saving the script never does.

- **tags**: the world's location of each scene (one pick-one question: a scene
  has one location), and its characters and objects in each shot, by asset name
  (``mara`` or ``mara:older``). One yes/no question per character and object, so
  a shot can have any number of them; a pick-one question chooses the variation
  when the text asks for one. The caller only adds these to what is there.
- **readiness**: which of a few things the text does not say yet. A clip is asked
  :data:`CLIP_CHECKS` as a whole (it becomes one multi-shot video); each shot of a
  still piece is asked :data:`FRAME_CHECKS` (it becomes one image). It only says
  what is missing, never what it should be: the writer decides.

The model is ``TEXT_MODEL`` (pinned, so the yes/no cut-off keeps meaning the same
thing), with the ``JEV_API_KEY`` key (or none, where a proxy adds it). Nothing here writes files.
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

#: Asked of a whole clip of a video piece: what a multi-shot video needs to be told.
CLIP_CHECKS = {
    "Who or what is seen": "Does the text say who or what is seen in its shots?",
    "What happens": "Does the text say what happens or what changes?",
    "Framing": "Does the text say how the shots are framed (for example wide, medium or close-up)?",
    "Camera": "Does the text say whether or how the camera moves (for example still, pan, tracking, push in)?",
}
#: Asked of each shot of a still piece: what one image needs to be told.
FRAME_CHECKS = {
    "Framing": "Does the text say how wide or close the shot is (for example wide, medium or close-up)?",
    "Camera angle": "Does the text say the camera angle (for example eye level, low angle, high angle, overhead)?",
    "Who or what is seen": "Does the text say who or what is seen?",
    "Emotion": "Does the text say how the characters feel, or what their faces or bodies express?",
}
#: Only asked about a shot with a character in it or a line of dialogue.
NEEDS_CHARACTERS = ["Emotion"]

#: The choice that means "no particular variation" (not a valid asset name, so it cannot clash).
_ANY = "-"


def _post(request: Dict) -> Dict[str, Any]:
    """One System One call. Returns ``answers``; raises if the call fails."""
    import httpx

    # Where a proxy adds the key on its own (a cloud session), any placeholder will do.
    key = os.environ.get("JEV_API_KEY") or "proxy-injected"
    response = httpx.post(TYPESAFE_URL, json={"model": TEXT_MODEL, **request},
                          headers={"Authorization": f"Bearer {key}"}, timeout=60)
    if response.status_code in (401, 403):
        raise RuntimeError(f"Jev refused the key ({response.status_code}): check JEV_API_KEY (see backend/.env)")
    if response.status_code != 200:
        raise RuntimeError(f"Jev answered {response.status_code}: {response.text[:200]}")
    return response.json()["answers"]


def _asset(asset: Dict) -> Dict[str, str]:
    return {"name": asset["name"], "description": asset.get("description", "").strip()[:300]}


def _shot_request(world: Dict, scene: Dict, shot: Dict) -> Dict:
    """The tags, asked of the whole shot: which characters and objects are in it, and in which variation."""
    questions: Dict[str, Dict] = {}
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


def _checks_request(text: str, checks: Dict[str, str]) -> Dict:
    """Yes/no questions, one per item of ``checks``, asked of ``text``."""
    return {"state": {"text": text},
            "questions": {f"check_{i}": {"type": "noul", "instructions": question}
                          for i, question in enumerate(checks.values())}}


def _missing(checks: Dict[str, str], answers: Dict, skip: List[str] = ()) -> List[str]:
    return [item for i, item in enumerate(checks) if item not in skip and answers[f"check_{i}"]["noul"] < YES]


def _tags(world: Dict, answers: Dict) -> Dict[str, List[str]]:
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
    return {"chars": tags["characters"], "objs": tags["objects"]}


def _scene_request(world: Dict, scene: Dict) -> Dict:
    """One pick-one question: the scene's one location, or none of them."""
    criteria = {_ANY: "None of these locations"}
    criteria.update({asset["name"]: asset.get("description", "").strip()[:300] or None
                     for asset in world.get("locations", [])})
    state = {"scene": scene["heading"], "scene_summary": scene["summary"] or None,
             "shots": [shot["action"] for shot in scene["shots"]] or None}
    return {"state": state, "questions": {"location": {
        "type": "choice", "instructions": "Where does this scene happen?", "criteria": criteria}}}


def check(world: Dict, scenes: List[Dict], unit_text: str, mode: str) -> Dict[str, Any]:
    """Tag and check one clip (``mode`` ``"video"``) or one scene (``"still"``).

    ``scenes``: each with ``key``, ``heading``, ``summary``, ``tag`` (whether to ask its location) and ``shots``
    (each with ``key``, ``action``, ``dialogue``, ``characters`` (the tags it has) and ``tag``: whether to ask its
    characters and objects).
    ``unit_text`` is the clip's whole text, asked :data:`CLIP_CHECKS` in video mode.

    Returns ``{"scenes": {key: [locations]}, "shots": {key: {"chars", "objs", "missing"}}, "missing": [...]}``:
    a shot's ``missing`` only in still mode, the unit's ``missing`` only in video mode. Raises if any call fails.
    """
    jobs = []  # (kind, key, extra, request)
    for scene in scenes:
        if scene["tag"] and world.get("locations"):
            jobs.append(("scene", scene["key"], None, _scene_request(world, scene)))
        for shot in scene["shots"]:
            if shot["tag"]:
                jobs.append(("shot", shot["key"], shot, _shot_request(world, scene, shot)))
            if mode == "still":
                jobs.append(("frame", shot["key"], shot, _checks_request(shot["action"], FRAME_CHECKS)))
    if mode == "video":
        jobs.append(("clip", None, None, _checks_request(unit_text, CLIP_CHECKS)))
    with ThreadPoolExecutor(max_workers=8) as pool:
        answers = list(pool.map(lambda job: _post(job[3]) if job[3]["questions"] else {}, jobs))
    result: Dict[str, Any] = {"scenes": {}, "shots": {}, "missing": []}
    for (kind, key, shot, _), answer in zip(jobs, answers):
        if kind == "scene":
            choice = answer["location"]["choice"]
            result["scenes"][key] = [] if choice == _ANY else [choice]
        elif kind == "shot":
            result["shots"].setdefault(key, {}).update(_tags(world, answer))
        elif kind == "frame":
            result["shots"].setdefault(key, {})["_frame"] = (shot, answer)
        else:
            result["missing"] = _missing(CLIP_CHECKS, answer)
    for entry in result["shots"].values():
        if "_frame" in entry:
            shot, answer = entry.pop("_frame")
            has_characters = bool(entry.get("chars") or shot.get("characters") or shot["dialogue"])
            entry["missing"] = _missing(FRAME_CHECKS, answer, [] if has_characters else NEEDS_CHARACTERS)
    return result
