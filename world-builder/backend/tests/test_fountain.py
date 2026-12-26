"""Reading Fountain, the hidden notes, and carrying them from the saved script to an edited one."""

import pytest

from app.fountain import carry_notes, parse, rename_cues, slug, strip_notes, write_notes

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


def test_likely_mistakes_are_pointed_out_in_spanish():
    text = "INT. PATIO - DÍA\n\nLlueve.\n\nCOCINA DE MARÍA - NOCHE\n\nMaría entra.\n\nMARÍA\n\nHola.\n"
    assert [problem["line"] for problem in parse(text)["lint"]] == [4, 8]


@pytest.mark.parametrize("name, expected", [
    ("María José", "maria_jose"), ("Íñigo", "inigo"), ("Łucja", "lucja"), ("Mara Jones", "mara_jones"),
    ("mar_a", "mar_a")])
def test_a_name_with_accents_stays_readable(name, expected):
    assert slug(name) == expected


def test_a_heading_can_follow_a_section_with_no_blank_line():
    script = parse("# One\n= A note.\nINT. KITCHEN - DAY\n\nMara walks in.\n\n# Two\nEXT. PIER - NIGHT\n\nBoats.\n")
    assert [(scene["heading"], len(scene["shots"])) for scene in script["scenes"]] == [
        ("INT. KITCHEN - DAY", 1), ("EXT. PIER - NIGHT", 1)]


def test_a_title_page_can_have_a_blank_line_above_it_and_accents():
    script = parse("\nTitle: El farol\nCréditos: Un cuento\n\nINT. COCINA - DÍA\n\nMara entra.\n")
    assert script["title"] == "El farol" and script["lint"] == []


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


def test_a_shot_keeps_its_id_when_only_its_dialogue_grows():
    longer = "Who lit this? Nobody has lived here since my grandmother left, and the door was locked from the inside."
    changes, _, shots = carried(strip_notes(SAVED).replace("Who lit this?", longer * 2))
    assert shots == [["a", "b"], ["c"]] and changes["gone"] == []


def test_a_shot_added_among_similar_ones_takes_no_id_of_theirs():
    saved = "INT. K - DAY [[wb: id=s]]\n\n" + "\n\n".join(
        f"Mara looks at the {what}. [[wb: id={what}]]" for what in ("door", "window", "floor"))
    new = parse("INT. K - DAY\n\nMara looks at the lamp.\n\nMara looks at the door, slowly.\n\n"
                "Mara looks at the big window.\n\nMara looks at the floor.\n")
    carry_notes(parse(saved), new)
    assert [shot["note"].get("id") for shot in new["scenes"][0]["shots"]] == [None, "door", "window", "floor"]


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
