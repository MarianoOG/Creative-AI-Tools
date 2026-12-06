"""Tags and checklist with TypeSafe's Jev model (System One API): small yes/no questions, answered in parallel.

For the scenes and shots that changed:

- **tags**: the world's location of each scene (one pick-one question: a scene
  has one location), and its characters and objects in each shot, by asset name
  (``mara`` or ``mara:older``). One yes/no question per character and object, so
  a shot can have any number of them; a pick-one question chooses the variation
  when the text asks for one. The caller only adds these to what is there.
- **type**: in an episode with mixed media, what kind of shot it is (one
  pick-one question of :data:`SHOT_TYPES`): animation, made by the app, or an
  insert (motion graphics or real footage), which the app never generates.
- **checklist**: which of :data:`CHECKLIST` each shot's text does not mention, in
  two groups: the frame items asked of its ``Frame:`` text, the animation items
  of its ``Animation:`` text. It only says what is missing, never what it should
  be: the writer decides.

Three requests per shot (its tags, its frame checks, its animation checks), one
more for a shot whose type is asked, and one per scene that needs its location,
all sent at the same time. The model is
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

#: What every shot is checked for, and the yes/no question asked for each. The model only says which are not
#: mentioned. The frame group is asked of the shot's ``Frame:`` text, the animation group of its ``Animation:``
#: text (both of the whole shot when it does not have them).
FRAME_CHECKS = {
    "Framing (how wide or close)": "Does the text say how wide or close the shot is (for example wide, medium or close-up)?",
    "Camera angle": "Does the text say the camera angle (for example eye level, low angle, high angle, overhead)?",
    "Who or what is in frame": "Does the text say who or what is seen?",
    "Emotion": "Does the text say how the characters feel, or what their faces or bodies express?",
}
ANIMATION_CHECKS = {
    "What happens": "Does the text say what happens or what changes?",
    "Character movement": "Does the text say how the characters or objects move (for example walks, turns, jumps, falls)?",
    "Camera movement": "Does the text say whether or how the camera moves (for example static, pan, tracking, push in)?",
    "Sound (ambience or effects)": "Does the text describe any sound, such as ambience, effects or music?",
}
CHECK_GROUPS = {"Frame": list(FRAME_CHECKS), "Animation": list(ANIMATION_CHECKS)}
CHECKS = {**FRAME_CHECKS, **ANIMATION_CHECKS}
CHECKLIST = list(CHECKS)

#: Only asked about a shot with a character in it or a line of dialogue.
NEEDS_CHARACTERS = ["Emotion"]

#: What a shot can be, and how the model is told each apart. Only ``animation`` is generated (frame, then video);
#: the others are **inserts**: a slot in the timeline for a file made or filmed elsewhere.
SHOT_TYPES = {
    "animation": "An animated shot of the story itself: its characters, places or objects seen and acting.",
    "graphics": "Motion graphics: text or titles on screen, a chart, diagram, map, timeline, icons, a logo or an "
                "infographic, rather than the story's world.",
    "footage": "Real footage: filmed live action of real people, places or things, a screen recording, or stock or "
               "archival video, rather than something drawn.",
}
SHOT_TYPE_NAMES = {"animation": "Animation", "graphics": "Motion graphics", "footage": "Footage"}
INSERT_TYPES = ("graphics", "footage")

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


def _checks_request(shot: Dict, group: str) -> Dict:
    """One checklist group, asked of the part of the shot it is about."""
    items = CHECK_GROUPS[group]
    text = shot.get(group.lower()) or shot["action"]
    state = {"text": text, "dialogue": shot["dialogue"] or None} if group == "Animation" else {"text": text}
    return {"state": state, "questions": {f"check_{CHECKLIST.index(item)}": {"type": "noul", "instructions": CHECKS[item]}
                                          for item in items}}


def _type_request(scene: Dict, shot: Dict) -> Dict:
    """One pick-one question: what kind of shot this is."""
    state = {"scene": scene["heading"], "scene_summary": scene["summary"] or None, "shot": shot["action"]}
    return {"state": state, "questions": {"type": {
        "type": "choice", "instructions": "What kind of shot is this?", "criteria": SHOT_TYPES}}}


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
        if f"check_{i}" in answers and answers[f"check_{i}"]["noul"] < YES
        and (has_characters or item not in NEEDS_CHARACTERS)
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
    and ``shots`` (each with ``key``, ``action``, ``dialogue``, when marked its ``frame`` and ``animation`` text, and
    optionally ``tag`` (ask its tags and checklist; on unless ``False``) and ``classify`` (ask its type)).

    Returns ``{"scenes": {key: [locations]}, "shots": {key: {"chars", "objs", "missing", "type"}}}``: a shot has
    ``chars``, ``objs`` and ``missing`` when its tags were asked, ``type`` when its type was.
    Raises if any call fails.
    """
    jobs = []  # (kind, key, extra, request)
    for scene in scenes:
        if scene["tag"] and world.get("locations"):
            jobs.append(("scene", scene["key"], None, _scene_request(world, scene)))
        for shot in scene["shots"]:
            if shot.get("tag", True):
                jobs.append(("shot", shot["key"], shot, _shot_request(world, scene, shot)))
                for group in CHECK_GROUPS:
                    jobs.append(("checks", shot["key"], shot, _checks_request(shot, group)))
            if shot.get("classify"):
                jobs.append(("type", shot["key"], shot, _type_request(scene, shot)))
    with ThreadPoolExecutor(max_workers=8) as pool:
        answers = list(pool.map(lambda job: _post(job[3]) if job[3]["questions"] else {}, jobs))
    # A shot's answers come in three requests: its tags, then its two checklist groups.
    merged: Dict[str, Dict] = {}
    for (kind, key, _, _), answer in zip(jobs, answers):
        if kind in ("shot", "checks"):
            merged.setdefault(key, {}).update(answer)
    result: Dict[str, Any] = {"scenes": {scene["key"]: [] for scene in scenes if scene["tag"]}, "shots": {}}
    for (kind, key, shot, _), answer in zip(jobs, answers):
        if kind == "scene":
            choice = answer["location"]["choice"]
            result["scenes"][key] = [] if choice == _ANY else [choice]
        elif kind == "shot":
            result["shots"].setdefault(key, {}).update(_shot_answer(world, shot, merged[key]))
        elif kind == "type":
            choice = answer["type"]["choice"]
            result["shots"].setdefault(key, {})["type"] = choice if choice in SHOT_TYPES else "animation"
    return result

