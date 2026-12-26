"""Fountain screenplays (https://fountain.io) as text: read one, compare two versions, write the app's notes.

What a storyboard needs from a script: the title page, **sections** (``# Opening``; a video piece reads the deepest
level as its clips), **scenes** (``INT. KITCHEN - DAY``, or any line starting with ``.``) with their ``= synopsis``, and
**shots**: each action paragraph is one, and the dialogue under it belongs to it.

The app keeps an id and the tags of each section, scene and shot in a hidden note at the end of its last line:
``[[wb: id=a3f9c2; chars=fox, mara:older; objs=lantern]]``. A tag key that is there but empty means "tagged, nothing
in it". Editors never see these notes (:func:`strip_notes`); saving puts them back (:func:`carry_notes`).
"""

import re
import unicodedata
from collections import Counter
from difflib import SequenceMatcher

#: Tag field -> its key in a note.
NOTE_KEYS = {"locations": "loc", "characters": "chars", "objects": "objs"}
#: How alike (0 to 1) an edited shot or scene must be to a saved one to keep its id.
SIMILAR = 0.5
#: How many saved shots an edited one is compared with letter by letter, which is slow: those with most words in common.
CANDIDATES = 5

_APP_NOTE = re.compile(r"[ \t]*\[\[wb:([^\]\n]*)\]\]")
_USER_NOTE = re.compile(r"\[\[.*?\]\]", re.S)
_BONEYARD = re.compile(r"/\*.*?\*/", re.S)
_HEADING = re.compile(r"^(INT|EXT|EST|INT\.?/EXT|I/E)[.\s]", re.I)
_SCENE_NUMBER = re.compile(r"\s*#[\w.\-]+#\s*$")
_TITLE_KEY = re.compile(r"^([^\W\d_](?:[^\W\d_]| )*):(.*)$")
#: These two are matched against a line without its accents.
_HEADING_LIKE = re.compile(
    r"^[A-Z0-9 .'/&,]+ - .*(DAY|NIGHT|MORNING|EVENING|AFTERNOON|DAWN|DUSK|LATER|CONTINUOUS|SAME"
    r"|DIA|NOCHE|MANANA|TARDE|AMANECER|ATARDECER)$")
_NAME_ALONE = re.compile(r"[A-Z][A-Z0-9 .'\-]*(\s*\(.*\))?")


def _plain(text: str) -> str:
    """``text`` without its accents: ``María`` -> ``Maria``."""
    letters = unicodedata.normalize("NFD", text.translate(str.maketrans("łŁøØđĐ", "lLoOdD")))
    return "".join(char for char in letters if not unicodedata.combining(char))


def slug(name) -> str:
    """A name as files and tags spell it: ``María Jones`` -> ``maria_jones``."""
    return old_slug(_plain(str(name)))


def old_slug(name) -> str:
    """How names with accents were spelled before (``María`` -> ``mar_a``), as they still are in older worlds."""
    return re.sub(r"[^a-z0-9]+", "_", str(name).lower()).strip("_")


# --- the app's notes ---------------------------------------------------------------

def strip_notes(text: str) -> str:
    """The text without the app's notes. The writer's own ``[[notes]]`` stay."""
    return _APP_NOTE.sub("", text)


def _read_note(body: str) -> dict:
    pairs = {key.strip(): value.strip() for key, sep, value in (part.partition("=") for part in body.split(";")) if sep}
    note = {"id": pairs["id"]} if pairs.get("id") else {}
    return note | {field: [item.strip() for item in pairs[key].split(",") if item.strip()]
                   for field, key in NOTE_KEYS.items() if key in pairs}


def noted(script: dict) -> list:
    """Everything that carries a note: sections, scenes and shots."""
    return script["sections"] + [item for scene in script["scenes"] for item in (scene, *scene["shots"])]


def write_notes(text: str, script: dict) -> str:
    """``text`` with the note of each section, scene and shot of ``script`` (its :func:`parse`) at its last line."""
    lines = strip_notes(text).split("\n")
    for item in noted(script):
        note = item["note"]
        parts = [f"id={note['id']}"] if note.get("id") else []
        parts += [f"{key}={', '.join(note[field])}" for field, key in NOTE_KEYS.items() if field in note]
        if parts:
            lines[item["end"]] = f"{lines[item['end']].rstrip()} [[wb: {'; '.join(parts)}]]"
    return "\n".join(lines)


# --- reading a script ----------------------------------------------------------------

def _is_heading(line: str) -> bool:
    return bool(_HEADING.match(line)) or (line.startswith(".") and not line.startswith(".."))


def _cue_words(line: str) -> str:
    """A dialogue cue without its extension (``(V.O.)``) and marks."""
    return re.sub(r"\(.*?\)", "", line.lstrip("@")).replace("^", "").strip()


def _is_cue(line: str) -> bool:
    name = _cue_words(line)
    return line.startswith("@") or (name == name.upper() and any(map(str.isalpha, name)) and not line.endswith("TO:"))


def _is_transition(line: str) -> bool:
    return (line.isupper() and line.endswith("TO:")) or (line.startswith(">") and not line.endswith("<"))


def parse(text: str) -> dict:
    """``title``, ``synopsis``, ``sections``, ``scenes`` (each with its ``shots``), ``elements`` (what a preview shows)
    and ``lint`` (likely mistakes, by line). Lines count from 0; ``note`` is the app's note of each item."""
    clean = strip_notes(text)
    for pattern in (_USER_NOTE, _BONEYARD):  # blanked, keeping line numbers
        clean = pattern.sub(lambda match: "\n" * match.group().count("\n"), clean)
    lines = [line.strip() for line in clean.split("\n")]
    elements, lint, sections, scenes = [], [], [], []

    def show(kind, text):
        elements.append({"type": kind, "text": text})

    def warn(line, message):
        lint.append({"line": line, "message": message})

    def end_of_paragraph(start):
        return next((n for n in range(start, len(lines)) if not lines[n]), len(lines))

    for opener, closer, what in (("[[", "]]", "note"), ("/*", "*/", "boneyard comment")):
        if opener in clean:
            warn(clean[:clean.find(opener)].count("\n"),
                 f"This {what} is never closed with {closer}, so it is read as text.")

    page, at = {}, 0
    top = next((number for number, line in enumerate(lines) if line), 0)
    if _TITLE_KEY.match(lines[top]):
        at, key = end_of_paragraph(top), None
        for line in clean.split("\n")[top:at]:
            if match := _TITLE_KEY.match(line):
                key = match[1].strip().lower()
                page[key] = match[2].strip()
            else:
                page[key] = f"{page[key]}\n{line.strip()}".strip()
        show("title", page.get("title", ""))
        for key, value in page.items():
            if key != "title":
                show("title_field", f"{key.capitalize()}: {value}")

    while at < len(lines):
        line, start, scene = lines[at], at, scenes[-1] if scenes else None
        after_blank = at == 0 or not lines[at - 1] or lines[at - 1].startswith(("#", "="))  # those are one line each
        end = end_of_paragraph(at)
        at += 1
        if not line or line.startswith("==="):
            continue
        if after_blank and not _is_heading(line):
            _warn_line(line, start, end == at, warn)
        if line.startswith("#"):
            title = line.lstrip("#")
            sections.append({"title": title.strip(), "level": len(line) - len(title), "start": start, "end": start})
            show("section", title.strip())
        elif line.startswith("=") and not line.startswith("=="):
            show("synopsis", line[1:].strip())
            if scene:
                scene["summary"] = f"{scene['summary']}\n{line[1:].strip()}".strip()
        elif after_blank and _is_heading(line):
            heading = _SCENE_NUMBER.sub("", line)
            heading = heading[heading.startswith("."):].strip()
            scenes.append({"heading": heading, "summary": "", "start": start, "end": start, "shots": []})
            show("heading", heading)
        elif after_blank and _is_transition(line):
            show("transition", line.lstrip(">").strip())
        elif after_blank and not line.startswith("!") and _is_cue(line) and end > at:
            said = {"character": slug(_cue_words(line)), "cue": line.lstrip("@").strip(), "parenthetical": "",
                    "text": ""}
            show("character", said["cue"])
            for words in lines[at:end]:
                aside = words.startswith("(") and words.endswith(")")
                show("parenthetical" if aside else "dialogue", words)
                if aside:
                    said["parenthetical"] = f"{said['parenthetical']} {words}".strip()
                else:
                    said["text"] = f"{said['text']}\n{words}".strip()
            if scene and scene["shots"]:
                scene["shots"][-1]["dialogue"].append(said)
            else:
                warn(start, "Dialogue before any action line belongs to no shot. "
                     "Add an action line above it that says what we see.")
            at = end
        else:
            paragraph = lines[start:end]
            centered = all(part.startswith(">") and part.endswith("<") for part in paragraph)
            action = "\n".join(paragraph).removeprefix("!").strip()
            show("centered" if centered else "action", action)
            if scene:
                scene["shots"].append({"action": action, "dialogue": [], "start": start, "end": end - 1})
            else:
                warn(start, "Text before the first scene heading is in no scene, so it is no shot. "
                     "Start the script with a heading such as INT. PLACE - DAY.")
            at = end
    for scene in scenes:
        if not scene["shots"]:
            warn(scene["start"], "This scene has no action yet, so it has no shots.")

    script = {"title": page.get("title", ""), "synopsis": page.get("synopsis", ""), "sections": sections,
              "scenes": scenes, "elements": elements, "lint": sorted(lint, key=lambda item: item["line"])}
    _attach_notes(text, noted(script))
    return script


def _warn_line(line: str, number: int, alone: bool, warn) -> None:
    """Say so when a line was probably meant as something else than it is read as."""
    plain = _plain(line)
    if _HEADING_LIKE.match(plain):
        warn(number, "This looks like a scene heading. Start it with INT. or EXT. (or a period) so it is read as one.")
    elif not alone or line.endswith("TO:"):
        return
    elif line.isupper() and line.endswith(":"):
        warn(number, "Transitions end in TO: (CUT TO:). Start the line with > to make any other line one.")
    elif _NAME_ALONE.fullmatch(plain) and len(_cue_words(line).split()) <= 3 and not line.endswith("."):
        warn(number, "A name on its own, with a blank line under it, is read as action. Put what they say on the next "
             "line, with no blank line in between.")


def _attach_notes(text: str, items: list) -> None:
    """Give each note in ``text`` to the item on its line; one on a line of its own goes to the item before it."""
    for item in items:
        item["note"] = {}
    for number, line in enumerate(text.split("\n")):
        for match in _APP_NOTE.finditer(line):
            above = [item for item in items if item["start"] <= number]
            owner = max(above, key=lambda item: item["start"], default=None)
            if owner and not owner["note"]:
                owner["note"] = _read_note(match[1])


def shot_text(shot: dict) -> str:
    """A shot's words, to compare versions: its action, then who says what."""
    said = [f"{line['cue']} {line['parenthetical']} {line['text']}".strip() for line in shot["dialogue"]]
    return "\n".join([shot["action"], *said]).strip()


def speaker_names(said: dict) -> set:
    """What the character who says a line of dialogue can be called in the world."""
    return {said["character"], old_slug(_cue_words(said["cue"]))}


def rename_cues(text: str, old: str, new: str) -> str:
    """Rename every dialogue cue of character ``old`` (``OLD CRAB (V.O.)`` -> ``CRAB BOSS (V.O.)``)."""
    lines = ["", *text.split("\n"), ""]
    for at in range(1, len(lines) - 1):
        name = _cue_words(lines[at])
        if not lines[at - 1].strip() and lines[at + 1].strip() and _is_cue(lines[at].strip()) \
                and old in (slug(name), old_slug(name)):
            lines[at] = lines[at].replace(name, new.replace("_", " ").upper(), 1)
    return "\n".join(lines[1:-1])


# --- clips: the shots under each section -------------------------------------------------

def clip_sections(script: dict) -> list:
    """The sections that make clips: those of the deepest level used. Empty when the script has none."""
    deepest = max((section["level"] for section in script["sections"]), default=0)
    return [section for section in script["sections"] if section["level"] == deepest]


def clip_of(script: dict, shot: dict) -> dict | None:
    """The clip section a shot is under: the last one above it, or the first one for shots above them all."""
    clips = clip_sections(script)
    return next((clip for clip in reversed(clips) if clip["start"] < shot["start"]), clips[0] if clips else None)


# --- carrying notes from the saved version to an edited one ----------------------------------

def _alike(a: str, b: str) -> float:
    return SequenceMatcher(None, a, b, autojunk=False).ratio()


def _alike_shots(a: dict, b: dict) -> float:
    """How alike two shots are: in all their words, or in their action alone, whatever is now said in them."""
    whole = _alike(shot_text(a), shot_text(b))
    return max(whole, _alike(a["action"], b["action"])) if a["dialogue"] or b["dialogue"] else whole


def _words_shared(a: dict, b: dict) -> float:
    """A quick guess of :func:`_alike_shots`."""
    found = []
    for one, other in ((shot_text(a), shot_text(b)), (a["action"], b["action"])):
        one, other = Counter(one.lower().split()), Counter(other.lower().split())
        found.append((one & other).total() / max(one.total() + other.total(), 1))
    return max(found)


def _pair_in_order(old: list, new: list) -> dict:
    """New shot index -> the saved one it was, in the same order: the pairs that are most alike in all, not each shot
    on its own, or a new shot could take the place of the one after it."""
    alike = [[0] * len(new) for _ in old]
    for j, shot in enumerate(new):
        for i in sorted(range(len(old)), key=lambda i: -_words_shared(old[i], shot))[:CANDIDATES]:
            score = _alike_shots(old[i], shot)
            alike[i][j] = score if score >= SIMILAR else 0
    best = [[0] * (len(new) + 1) for _ in range(len(old) + 1)]  # the most that the shots from here on can add up to
    for i in reversed(range(len(old))):
        for j in reversed(range(len(new))):
            best[i][j] = max(best[i + 1][j], best[i][j + 1], best[i + 1][j + 1] + alike[i][j])
    pairs, i, j = {}, 0, 0
    while i < len(old) and j < len(new):
        if best[i][j] == best[i + 1][j]:
            i += 1
        elif best[i][j] == best[i][j + 1]:
            j += 1
        else:
            pairs[j] = i
            i, j = i + 1, j + 1
    return pairs


def _pair_shots(old_shots: list, new_shots: list) -> tuple[dict, set]:
    """New shot index -> the saved one it was, and which of them moved. Equal runs first; between them, an edited
    shot is a saved one it is like, in order; then a saved shot found unchanged elsewhere has moved."""
    old, new = ([shot_text(shot) for shot in shots] for shots in (old_shots, new_shots))
    pairs, moved = {}, set()
    for tag, i1, i2, j1, j2 in SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        if tag == "equal":
            pairs.update(zip(range(j1, j2), range(i1, i2)))
        elif tag == "replace":
            found = _pair_in_order(old_shots[i1:i2], new_shots[j1:j2])
            pairs.update({j1 + j: i1 + i for j, i in found.items()})
    free = [i for i in range(len(old)) if i not in pairs.values()]
    for j, words in enumerate(new):
        if j not in pairs and (i := next((i for i in free if old[i] == words), None)) is not None:
            free.remove(i)
            pairs[j] = i
            moved.add(j)
    return pairs, moved


def _pair_groups(old: list, new: list, votes: Counter, words, thresholds: tuple) -> dict:
    """New scene (or section) index -> the saved one most of its shots came from (``votes``), else one with the same
    (or a similar) text."""
    pairs = {}
    for (j, i), _ in votes.most_common():
        if j not in pairs and i not in pairs.values():
            pairs[j] = i
    for threshold in thresholds:
        for j, item in enumerate(new):
            if j not in pairs:
                score, i = max(((_alike(words(other), words(item)), -i) for i, other in enumerate(old)
                                if i not in pairs.values()), default=(0, 0))
                if score >= threshold:
                    pairs[j] = -i
    return pairs


def carry_notes(old: dict, new: dict) -> dict:
    """Give everything in ``new`` (an edited script, without notes) the note of what it was in ``old``. Returns what
    changed: how many scenes and shots, and the ids of the shots edited (``edited``) and gone (``gone``)."""
    before = [(s, shot) for s, scene in enumerate(old["scenes"]) for shot in scene["shots"]]
    after = [(s, shot) for s, scene in enumerate(new["scenes"]) for shot in scene["shots"]]
    pairs, moved = _pair_shots([shot for _, shot in before], [shot for _, shot in after])

    def scene_words(scene):
        return f"{scene['heading']}\n{scene['summary']}"

    scenes = _pair_groups(old["scenes"], new["scenes"], Counter((after[j][0], before[i][0]) for j, i in pairs.items()),
                          scene_words, (1, SIMILAR))
    votes = Counter()
    for j, i in pairs.items():
        to, source = clip_of(new, after[j][1]), clip_of(old, before[i][1])
        if to and source and to["level"] == source["level"]:
            votes[new["sections"].index(to), old["sections"].index(source)] += 1
    sections = _pair_groups(old["sections"], new["sections"], votes, lambda section: section["title"], (1,))

    for items, saved, matches in ((new["scenes"], old["scenes"], scenes), (new["sections"], old["sections"], sections),
                                  ([shot for _, shot in after], [shot for _, shot in before], pairs)):
        for j, i in matches.items():
            items[j]["note"] = dict(saved[i]["note"])

    edited = [i for j, i in pairs.items() if shot_text(after[j][1]) != shot_text(before[i][1])]
    gone = [i for i in range(len(before)) if i not in pairs.values()]
    counts = {
        "scenes": {"added": len(new["scenes"]) - len(scenes), "removed": len(old["scenes"]) - len(scenes),
                   "modified": sum(scene_words(new["scenes"][j]) != scene_words(old["scenes"][i])
                                   for j, i in scenes.items())},
        "shots": {"added": len(after) - len(pairs), "removed": len(gone), "modified": len(edited),
                  "moved": sum(i not in edited and (j in moved or scenes.get(after[j][0]) != before[i][0])
                               for j, i in pairs.items())},
    }
    return counts | {"edited": [before[i][1]["note"].get("id") for i in edited],
                     "gone": [before[i][1]["note"].get("id") for i in gone]}
