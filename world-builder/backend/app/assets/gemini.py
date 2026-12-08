"""The asset list of a clip or scene, written by Google's Gemini (a small, fast model: this is extraction).

Jev answers yes/no questions; it cannot name what is not there. This reads one
clip (or one scene) with the world's asset list and returns:

- ``missing_assets``: characters, locations and objects the text shows that the
  world does not have yet (to create before generating),
- ``build_elsewhere``: what the video or image model should not make, to build in
  the edit: voice-over, on-screen text, motion graphics, real footage, music and
  sound effects.

It calls Google directly over HTTP, on Gemini's OpenAI-compatible endpoint, with
the key sent as ``Authorization: Bearer``: ``GEMINI_API_KEY`` locally; where a
proxy adds the key on its own (a cloud session), any placeholder will do.
``GEMINI_MODEL`` changes the model. Nothing here writes files.
"""

from __future__ import annotations

import json
import os
import re
from typing import Any, Dict, List

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite")

ASSET_TYPES = ("character", "location", "object")
#: What can be built elsewhere, as the pages name it.
ELSEWHERE_KINDS = {
    "voice_over": "Voice-over",
    "on_screen_text": "On-screen text",
    "motion_graphics": "Motion graphics",
    "footage": "Footage",
    "music": "Music",
    "sfx": "Sound effects",
}

INSTRUCTIONS = (
    "You read one part of a screenplay written in Fountain and list what it needs before an AI {target} model "
    "renders it. Only list what the text says; never add anything it does not mention.\n"
    "missing_assets: characters, locations and objects that are seen in the text and are not in the WORLD list "
    "(compare by meaning, not spelling: a WORLD asset described the same way is not missing). Someone only heard "
    "(V.O., O.S.) is not seen. On-screen text, titles and screens' contents are not objects. Small props that are "
    "only background need not be listed.\n"
    "build_elsewhere: what the {target} model should not make, to build in the edit: each line of voice-over or "
    "narration (word for word), on-screen text and titles (word for word), motion graphics, real footage, music, "
    "and sound effects the text names. Lines starting with = are notes for the writer, never shown: ignore them."
)

SCHEMA = {
    "type": "object",
    "properties": {
        "missing_assets": {"type": "array", "items": {"type": "object", "properties": {
            "type": {"type": "string", "enum": list(ASSET_TYPES)},
            "name": {"type": "string"},
            "description": {"type": "string"},
        }, "required": ["type", "name", "description"]}},
        "build_elsewhere": {"type": "array", "items": {"type": "object", "properties": {
            "kind": {"type": "string", "enum": list(ELSEWHERE_KINDS)},
            "what": {"type": "string"},
        }, "required": ["kind", "what"]}},
    },
    "required": ["missing_assets", "build_elsewhere"],
}


def _world_list(world: Dict) -> str:
    lines = []
    for folder, kind in (("characters", "character"), ("locations", "location"), ("objects", "object")):
        for asset in world.get(folder, []):
            description = " ".join(asset.get("description", "").split())[:200]
            lines.append(f"- {asset['name']} ({kind}): {description}")
    return "\n".join(lines) or "(no assets yet)"


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")


def asset_list(world: Dict, text: str, target: str = "video") -> Dict[str, List[Dict[str, str]]]:
    """``text`` (a clip's or a scene's Fountain) read against ``world``'s assets. ``target`` is ``video`` or
    ``image``. Raises if the call fails or answers something else than the schema."""
    import httpx

    body = {
        "model": MODEL,
        "reasoning_effort": "minimal",
        "messages": [
            {"role": "system", "content": INSTRUCTIONS.format(target=target)},
            {"role": "user", "content": f"WORLD:\n{_world_list(world)}\n\nTEXT:\n{text.strip()}"},
        ],
        "response_format": {"type": "json_schema", "json_schema": {"name": "asset_list", "schema": SCHEMA}},
    }
    key = os.environ.get("GEMINI_API_KEY") or "proxy-injected"
    response = httpx.post(GEMINI_URL, json=body, headers={"Authorization": f"Bearer {key}"}, timeout=60)
    if response.status_code != 200:
        raise RuntimeError(f"Gemini answered {response.status_code}: {response.text[:200]}")
    answer: Any = json.loads(response.json()["choices"][0]["message"]["content"])
    return clean(world, answer)


def clean(world: Dict, answer: Any) -> Dict[str, List[Dict[str, str]]]:
    """Keep what fits the schema, and drop a "missing" asset the world already has by that name."""
    known = {asset["name"] for folder in ("characters", "locations", "objects") for asset in world.get(folder, [])}
    missing, seen = [], set()
    for item in (answer or {}).get("missing_assets", []):
        name = _slug(str(item.get("name", "")))
        if item.get("type") in ASSET_TYPES and name and name not in known and name not in seen:
            seen.add(name)
            missing.append({"type": item["type"], "name": name, "description": str(item.get("description", ""))})
    elsewhere = [{"kind": item["kind"], "what": str(item.get("what", "")).strip()}
                 for item in (answer or {}).get("build_elsewhere", [])
                 if item.get("kind") in ELSEWHERE_KINDS and str(item.get("what", "")).strip()]
    return {"missing_assets": missing, "build_elsewhere": elsewhere}
