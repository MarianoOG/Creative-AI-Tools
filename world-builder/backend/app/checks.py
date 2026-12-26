"""What two small, cheap models say about a clip, a scene or a character before it is rendered.

- **Jev** (TypeSafe) answers yes/no questions: which characters, objects and location each shot shows (its tags), and
  what the text leaves out. It never says what to write.
- **Gemini** lists what Jev cannot name: assets the world does not have yet, and what to build in the edit.
"""

import json
import os
from concurrent.futures import ThreadPoolExecutor

import httpx

from app.fountain import old_slug, slug
from app.worlds import KINDS

#: Pinned: a new model can move where "yes" starts.
JEV_MODEL = os.environ.get("JEV_MODEL", "jev-1.14.0")
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite")
YES = 0.5

#: Asked of a whole clip: what a multi-shot video needs to be told.
CLIP_CHECKS = {
    "Who or what is seen": "Does the text say who or what is seen in its shots?",
    "What happens": "Does the text say what happens or what changes?",
    "Framing": "Does the text say how the shots are framed (for example wide, medium or close-up)?",
    "Camera": "Does the text say whether or how the camera moves (for example still, pan, tracking, push in)?",
}
#: Asked of each shot of a still piece: what one picture needs to be told.
FRAME_CHECKS = {
    "Framing": "Does the text say how wide or close the shot is (for example wide, medium or close-up)?",
    "Camera angle": "Does the text say the camera angle (for example eye level, low angle, high angle, overhead)?",
    "Who or what is seen": "Does the text say who or what is seen?",
    "Emotion": "Does the text say how the characters feel, or what their faces or bodies express?",
}
_HEIGHT = "Does the text give the character's height as a measurement (for example 140 cm or 1.4 m)?"
#: Asked of a character's description: what its sheet needs to be told.
CHARACTER_CHECKS = {
    "Height": _HEIGHT,
    "Age and kind": "Does the text say what the character is (for example a girl, a robot, a fox) and roughly how old?",
    "Build": "Does the text describe the character's build or body proportions (for example slim, stocky, long legs)?",
    "Face": "Does the text describe the character's face (for example its eyes, nose, skin or markings)?",
    "Hair or fur": "Does the text describe the character's hair or fur, or say that it has none?",
    "Clothing": "Does the text say what the character wears, or that it wears nothing?",
    "Colours": "Does the text name the colours of the character's main parts or clothes?",
}
#: Asked of what a variation changes.
VARIATION_CHECKS = {
    "What changes": "Does the text name something visible that is different, such as clothes, hair, age or an injury?",
    "New height": _HEIGHT,
}
#: What can be built outside, as the pages name it.
BUILD_ELSEWHERE = {"voice_over": "Voice-over", "on_screen_text": "On-screen text", "motion_graphics": "Motion graphics",
                   "footage": "Footage", "music": "Music", "sfx": "Sound effects"}


def _ask(who: str, url: str, body: dict) -> dict:
    # Where a proxy adds the key on its own (a cloud session), any placeholder will do.
    key = os.environ.get(f"{who.upper()}_API_KEY") or "proxy-injected"
    try:
        response = httpx.post(url, json=body, headers={"Authorization": f"Bearer {key}"}, timeout=60)
    except httpx.HTTPError as error:
        raise RuntimeError(f"{who} did not answer ({error}). Try again.") from error
    if response.status_code != 200:
        raise RuntimeError(f"{who} answered {response.status_code}: {response.text[:200]} (is {who.upper()}_API_KEY "
                           "right? see backend/.env)")
    return response.json()


# --- Jev ---------------------------------------------------------------------------------

#: The choice that means "none of these". No asset can be called this.
_NONE = "-"


def ask_jev(state: dict, questions: dict) -> dict:
    """Question id -> its answer: a probability of yes, or the option it picked."""
    if not questions:
        return {}
    answers = _ask("Jev", "https://api.typesafe.ai/v1/systemone",
                   {"model": JEV_MODEL, "state": state, "questions": questions})["answers"]
    return {question: answer.get("noul", answer.get("choice")) for question, answer in answers.items()}


def _about(asset: dict) -> str:
    return asset["description"].strip()[:300]


def _find_location(world: dict, scene: dict) -> list[str]:
    options = {asset["name"]: _about(asset) or None for asset in world["locations"]}
    options[_NONE] = "None of these locations"
    state = {"scene": scene["heading"], "scene_summary": scene["summary"] or None,
             "shots": [shot["action"] for shot in scene["shots"]]}
    found = ask_jev(state, {"location": {"type": "choice", "instructions": "Where does this scene happen?",
                                         "criteria": options}})["location"]
    return [] if found == _NONE else [found]


def _find_cast(world: dict, scene: dict, shot: dict) -> dict:
    """The characters and objects seen in a shot, each with the variation the text asks for."""
    questions = {}
    for kind in ("character", "object"):
        for asset in world[KINDS[kind]]:
            questions[f"{kind} {asset['name']}"] = {"type": "noul", "instructions": {
                "question": f"Is this {kind} seen in the shot?",
                kind: {"name": asset["name"], "description": _about(asset)}}}
            if len(asset["variations"]) > 1:
                options = {_NONE: "The text does not ask for a particular version"} | {
                    v["name"]: f"The text clearly asks for the {v['name']} version" for v in asset["variations"]}
                questions[f"{kind} {asset['name']} version"] = {
                    "type": "choice", "instructions": f"Which version of {asset['name']} does the shot ask for?",
                    "criteria": options}
    dialogue = " / ".join(f"{line['cue']}: {line['text']}" for line in shot["dialogue"])
    answers = ask_jev({"scene": scene["heading"], "scene_summary": scene["summary"] or None,
                       "shot": shot["action"], "dialogue": dialogue or None}, questions)
    cast = {"characters": [], "objects": []}
    for kind in ("character", "object"):
        for asset in world[KINDS[kind]]:
            if answers[f"{kind} {asset['name']}"] >= YES:
                version = answers.get(f"{kind} {asset['name']} version", _NONE)
                plain = version in (_NONE, asset["preferred"])
                cast[KINDS[kind]].append(asset["name"] if plain else f"{asset['name']}:{version}")
    return cast


def _left_out(text: str, checks: dict) -> list[str]:
    answers = ask_jev({"text": text}, {what: {"type": "noul", "instructions": question}
                                       for what, question in checks.items()})
    return [what for what in checks if answers[what] < YES]


def character_left_out(description: str, change: str) -> list[str]:
    """What a character's description leaves out and, for a new variation, what its ``change`` does."""
    left_out = _left_out(description, CHARACTER_CHECKS)
    if change.strip():
        resized = "Does the text change the character's age, size or species?"
        missing = _left_out(change, VARIATION_CHECKS | {"resized": resized})
        left_out += [what for what in missing if what in VARIATION_CHECKS
                     and not (what == "New height" and "resized" in missing)]  # same size, same height
    return left_out


def tag_and_question(world: dict, scenes: list[dict], text: str | None) -> dict:
    """Everything Jev says about ``scenes``, asked at once. ``text`` is the clip's words; ``None`` for a still piece,
    whose shots are questioned one by one.

    ``locations`` and ``cast`` are the tags found, by scene and shot id (hand-made ones are not asked again);
    ``left_out`` is by shot id, or under ``None`` for the clip."""
    shots = [(scene, shot) for scene in scenes for shot in scene["shots"]]
    with ThreadPoolExecutor(8) as pool:
        locations = {scene["id"]: pool.submit(_find_location, world, scene) for scene in scenes
                     if world["locations"] and not scene["locations"] and not scene["tags_manual"]}
        cast = {shot["id"]: pool.submit(_find_cast, world, scene, shot) for scene, shot in shots
                if not shot["tags_manual"]}
        left_out = ({None: pool.submit(_left_out, text, CLIP_CHECKS)} if text is not None else
                    {shot["id"]: pool.submit(_left_out, shot["action"], FRAME_CHECKS) for _, shot in shots})
    said = {"locations": {key: found.result() for key, found in locations.items()},
            "cast": {key: found.result() for key, found in cast.items()},
            "left_out": {key: found.result() for key, found in left_out.items()}}
    for _, shot in shots:  # nobody in the shot, nobody to have an emotion
        if text is None and not (shot["characters"] or shot["dialogue"]
                                 or said["cast"].get(shot["id"], {}).get("characters")):
            said["left_out"][shot["id"]] = [what for what in said["left_out"][shot["id"]] if what != "Emotion"]
    return said


# --- Gemini --------------------------------------------------------------------------------

_INSTRUCTIONS = """\
You read one part of a screenplay written in Fountain and list what it needs before an AI {target} model renders it. \
Only list what the text says; never add anything it does not mention.
missing_assets: characters, locations and objects that are seen in the text and are not in the WORLD list (compare by \
meaning, not spelling: a WORLD asset described the same way is not missing). Someone only heard (V.O., O.S.) is not \
seen. On-screen text, titles and screens' contents are not objects. Small props that are only background need not be \
listed.
build_elsewhere: what the {target} model should not make, to build in the edit: each line of voice-over or narration \
(word for word), on-screen text and titles (word for word), motion graphics, real footage, music, and sound effects \
the text names. Lines starting with = are notes for the writer, never shown: ignore them."""


def _list_of(**fields: dict) -> dict:
    return {"type": "array", "items": {"type": "object", "properties": fields, "required": list(fields)}}


_WORDS = {"type": "string"}
_ANSWER = {
    "missing_assets": _list_of(type={"type": "string", "enum": list(KINDS)}, name=_WORDS, description=_WORDS),
    "build_elsewhere": _list_of(kind={"type": "string", "enum": list(BUILD_ELSEWHERE)}, what=_WORDS),
}


def ask_gemini(world: dict, text: str, target: str) -> dict:
    """``missing_assets`` and ``build_elsewhere`` for a clip (``target`` "video") or a scene ("image")."""
    known = "\n".join(f"- {asset['name']} ({kind}): {' '.join(asset['description'].split())[:200]}"
                      for kind, list_ in KINDS.items() for asset in world[list_])
    answer = _ask("Gemini", "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions", {
        "model": GEMINI_MODEL,
        "reasoning_effort": "minimal",
        "messages": [{"role": "system", "content": _INSTRUCTIONS.format(target=target)},
                     {"role": "user", "content": f"WORLD:\n{known or '(no assets yet)'}\n\nTEXT:\n{text}"}],
        "response_format": {"type": "json_schema", "json_schema": {"name": "asset_list", "schema": {
            "type": "object", "properties": _ANSWER, "required": list(_ANSWER)}}},
    })
    return clean_answer(world, json.loads(answer["choices"][0]["message"]["content"]))


def clean_answer(world: dict, answer: dict) -> dict:
    """Without what the world already has by that name, what is listed twice, and what is empty."""
    names = {asset["name"] for list_ in KINDS.values() for asset in world[list_]}
    missing = []
    for item in answer["missing_assets"]:
        name = slug(item["name"])
        if name and not names & {name, old_slug(item["name"])} and item["type"] in KINDS:
            names.add(name)
            missing.append(item | {"name": name})
    elsewhere = [item for item in answer["build_elsewhere"] if item["kind"] in BUILD_ELSEWHERE and item["what"].strip()]
    return {"missing_assets": missing, "build_elsewhere": elsewhere}
