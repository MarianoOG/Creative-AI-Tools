"""Reading Fountain, the hidden notes, and carrying them from the saved script to an edited one."""

from app.fountain import carry_notes, parse, rename_cues, strip_notes, write_notes

SAVED = """Title: The Lantern
Synopsis: A girl finds a lantern.

# Opening [[wb: id=c1]]

INT. KITCHEN - DAY [[wb: id=s1; loc=kitchen]]

= The lantern is still warm.

Wide. Mara walks in. [[her note]] [[wb: id=a; chars=mara; objs=]]

MARA
(whispering)
Who lit this?

She sees the lantern on the table. [[wb: id=b]]

EXT. GARDEN - NIGHT [[wb: id=s2]]

The fox waits by the gate. [[wb: id=c]]
"""


def carried(text: str) -> tuple[dict, list, list]:
    old, new = parse(SAVED), parse(text)
    changes = carry_notes(old, new)
    return (changes, [scene["note"].get("id") for scene in new["scenes"]],
            [[shot["note"].get("id") for shot in scene["shots"]] for scene in new["scenes"]])


def test_a_script_is_read_with_its_notes():
    script = parse(SAVED)
    assert (script["title"], script["synopsis"], script["lint"]) == ("The Lantern", "A girl finds a lantern.", [])
    assert script["sections"][0]["title"] == "Opening" and script["sections"][0]["note"] == {"id": "c1"}
    kitchen, garden = script["scenes"]
    assert kitchen["summary"] == "The lantern is still warm." and kitchen["note"]["locations"] == ["kitchen"]
    first, second = kitchen["shots"]
    assert first["action"] == "Wide. Mara walks in."  # the writer's own note is not part of it
    assert first["note"] == {"id": "a", "characters": ["mara"], "objects": []}  # tagged with no object
    assert first["dialogue"] == [{"character": "mara", "cue": "MARA", "parenthetical": "(whispering)",
                                  "text": "Who lit this?"}]
    assert second["note"] == {"id": "b"} and len(garden["shots"]) == 1


def test_notes_are_hidden_and_written_back():
    clean = strip_notes(SAVED)
    assert "[[wb:" not in clean and "[[her note]]" in clean
    assert write_notes(clean, parse(SAVED)) == SAVED


def test_likely_mistakes_are_pointed_out():
    text = "KITCHEN - DAY\n\nMara walks.\n\nMARA\n\nFADE OUT:\n\nINT. EMPTY - DAY\n\nMARA\nHi. [[open\n"
    found = " ".join(problem["message"] for problem in parse(text)["lint"])
    for words in ("scene heading", "Text before the first scene heading", "name on its own", "TO:", "no action yet",
                  "never closed"):
        assert words in found
    assert any("belongs to no shot" in problem["message"] for problem in parse("INT. A - DAY\n\nMARA\nHi.\n")["lint"])


def test_forced_elements():
    scene = parse(".THE VOID\n\n!SHOUTING LOUDLY\n\n@mcCLANE\nYippee.\n")["scenes"][0]
    assert scene["heading"] == "THE VOID" and scene["shots"][0]["action"] == "SHOUTING LOUDLY"
    assert scene["shots"][0]["dialogue"][0]["cue"] == "mcCLANE"


def test_an_edit_keeps_the_ids_of_what_is_still_there():
    clean = strip_notes(SAVED)
    changes, scenes, shots = carried(clean)
    assert (scenes, shots) == (["s1", "s2"], [["a", "b"], ["c"]]) and not any(changes["shots"].values())

    changes, scenes, shots = carried("INT. KITCHEN - DAY\n\nWide. Mara walks in slowly.\n\nA window, close.\n")
    assert (scenes, shots) == (["s1"], [["a", None]])
    assert changes["shots"] == {"added": 1, "removed": 2, "modified": 1, "moved": 0}
    assert changes["edited"] == ["a"] and set(changes["gone"]) == {"b", "c"}

    _, _, shots = carried(clean.replace("The fox waits by the gate.", "Rain hammers the empty street."))
    assert shots[1] == [None]  # rewritten beyond recognition: a new shot
    changes, scenes, _ = carried(clean.replace("KITCHEN - DAY", "KITCHEN - NIGHT"))
    assert scenes == ["s1", "s2"] and changes["scenes"]["modified"] == 1


def test_moved_shots_and_scenes_keep_their_ids():
    changes, scenes, shots = carried("INT. KITCHEN - DAY\n\nWide. Mara walks in.\n\nEXT. GARDEN - NIGHT\n\n"
                                     "She sees the lantern on the table.\n\nThe fox waits by the gate.\n")
    assert (scenes, shots) == (["s1", "s2"], [["a"], ["b", "c"]]) and changes["shots"]["moved"] == 1
    _, scenes, shots = carried("EXT. GARDEN - NIGHT\n\nThe fox waits by the gate.\n\nINT. KITCHEN - DAY\n\n"
                               "Wide. Mara walks in.\n\nShe sees the lantern on the table.\n")
    assert (scenes, shots) == (["s2", "s1"], [["c"], ["a", "b"]])


def test_renaming_a_character_renames_only_their_dialogue():
    text = rename_cues(strip_notes(SAVED), "mara", "mara_jones")
    assert "\nMARA JONES\n(whispering)" in text and "Mara walks in." in text
