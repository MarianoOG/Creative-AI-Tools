"""Script: a piece as a Fountain screenplay, to write and to preview.

The app's own notes (ids and tags) are kept in the file and never shown in the editor. Saving calls no model.
"""

import html

import streamlit as st

import api
import ui

VIEWS = {"Write": ":material/edit_note:", "Preview": ":material/article:"}
HEIGHT = 640

#: Fountain to copy: what it is, and how it is written.
CHEAT_SHEET = [
    ("Title page (first lines of the script)", "Title: The piece's title\nSynopsis:\n    A line or two on the piece."),
    ("A clip (video pieces): a section. Everything under it, to the next section, is one video of up to 30 s.",
     "# The arrival"),
    ("Scene heading: one place and time", "INT. PLACE - DAY"),
    ("Scene heading outdoors", "EXT. PLACE - NIGHT"),
    ("Any other heading (starts with a period)", ".ANYWHERE AT ALL"),
    ("Scene summary (under the heading)", "= What this scene is about, in a line."),
    ("A shot: one paragraph of action. Say what is seen, how it is framed and how the camera moves, if it matters.",
     "Wide on the empty kitchen. Mara steps in, scared. The camera pushes in slowly."),
    ("Dialogue (right under the shot it belongs to)", "CHARACTER NAME\nWhat they say."),
    ("Dialogue with a parenthetical", "CHARACTER NAME\n(how they say it)\nWhat they say."),
    ("Voice over or off screen", "CHARACTER NAME (V.O.)\nWhat they say."),
    ("Transition", "CUT TO:"),
    ("A line in capitals that is action, not a name", "!A LINE IN CAPITALS"),
    ("A note to yourself (not part of any shot)", "[[A note to yourself.]]"),
    ("Text to ignore for now", "/* Anything in here is left out. */"),
]


def changes_line(changes: dict) -> str:
    """``+1 scene · −2 shots · 3 shots modified``, or nothing."""
    parts = []
    for unit in ("scene", "shot"):
        for change, count in changes[f"{unit}s"].items():
            words = {"added": f"+{ui.plural(count, unit)}", "removed": f"−{ui.plural(count, unit)}"}
            parts += [words.get(change, f"{ui.plural(count, unit)} {change}")] if count else []
    return " · ".join(parts)


def close_draft() -> None:
    """Drop the unsaved edits, and show the script anew."""
    st.session_state.drafts.pop((world, piece), None)
    st.session_state.revision = st.session_state.get("revision", 0) + 1  # a new key, so the editor starts anew


def replace_script(done: str, action: str, **arguments) -> None:
    if ui.act(done, action, world=world, piece=piece, **arguments):
        close_draft()


@st.dialog("Save the script?")
def confirm_save() -> None:
    removed = [ui.plural(changes[f"{unit}s"]["removed"], unit) for unit in ("scene", "shot")
               if changes[f"{unit}s"]["removed"]]
    if removed or changes["clips_removed"]:
        lost = [ui.plural(changes["frames_removed"], "frame")] if changes["frames_removed"] else []
        lost += [f"the clip “{ui.md(title)}”" for title in changes["clips_removed"]]
        st.warning(f"Removes {' and '.join(removed + lost)}. Their files stay on disk, unlinked.",
                   icon=":material/delete:")
    st.markdown(f"**Changes:** {changes_line(changes) or 'only spacing, notes or sections'}")
    if changes["frames_out_of_date"]:
        st.caption(f"{ui.plural(changes['frames_out_of_date'], 'frame')} will be flagged as out of date.")
    st.caption("The current script is kept as a version you can restore from the sidebar.")
    save, cancel = st.columns(2)
    if save.button("Save", type="primary", width="stretch", key="confirm"):
        replace_script("Saved the script.", "save_script", text=text)
        st.rerun()
    if cancel.button("Cancel", width="stretch"):
        st.rerun()


def sidebar() -> None:
    ratios, types = list(api.options()["aspect_ratios"]), ["video", "still"]
    for label, field, choices, help in (
            ("Aspect ratio", "aspect_ratio", ratios, "Every frame and clip of the piece uses this aspect ratio."),
            ("Type", "type", types, "Video: clips, one per section, made on the Video page. Still: one picture per "
                                    "shot, made on the Storyboard. Nothing is lost when you switch.")):
        key = f"{field}_{world}_{piece}_{view[field]}"  # with the saved value, to show it anew when it changes
        st.sidebar.selectbox(label, choices, index=choices.index(view[field]), key=key, help=help,
                             format_func=str.capitalize, on_change=ui.save_setting, args=(view, field, key))
    saved = {version["name"]: version["saved_at"] for version in view["versions"]}
    with st.sidebar.popover("Versions", icon=":material/history:", width="stretch", disabled=not saved):
        st.caption("The script as it was before each save, newest first. Restoring one links the frames of the shots "
                   "it brings back.")
        version = st.selectbox("Version", list(saved),
                               format_func=lambda name: saved[name][:16].replace("T", " ") + " UTC")
        if version:
            st.code(api.read_version(world=world, piece=piece, version=version), language=None, height=260)
            st.caption("Restoring keeps the current script as a version too, so it can be undone.")
            st.button("Restore this version", icon=":material/restore:", on_click=replace_script,
                      args=("Restored the version.", "restore_version"), kwargs={"version": version})


def bar() -> str:
    """The view picker, what a save would change, the problems, Save and Discard. Returns the picked view."""
    with ui.top_bar():
        picker, state, problems, save, discard = st.columns([3.2, 3.6, 1.7, 1.3, 1.3], vertical_alignment="center")
        with picker:
            picked = ui.view_picker(VIEWS, "script_view")
        if unsaved:
            state.markdown(f"**Unsaved:** {changes_line(changes) or 'only spacing, notes or sections changed'}")
        else:
            state.caption("No unsaved changes.")
        if found := preview["problems"]:
            lines = text.split("\n")
            with problems.popover(ui.plural(len(found), "problem"), icon=":material/warning:", width="stretch"):
                for problem in found:
                    quoted = lines[problem["line"]][:60].replace("`", "'") if problem["line"] < len(lines) else ""
                    st.markdown(f"- Line {problem['line'] + 1} `{quoted}`: {ui.md(problem['message'])}")
        else:
            problems.caption(":material/check: Script OK", help="No syntax problems, and everyone who speaks is a "
                                                                "character of this world.")
        if save.button("Save", type="primary", width="stretch", disabled=not unsaved, icon=":material/save:"):
            confirm_save()
        discard.button("Discard", width="stretch", disabled=not unsaved, help="Go back to the saved script.",
                       on_click=close_draft)
    return picked


def write() -> None:
    def keep_draft() -> None:
        st.session_state.drafts[world, piece] = st.session_state[key]

    editor, cheat_sheet = st.columns([5, 2], gap="medium")
    with editor:
        # The saved script is in the key, so the editor shows it anew when it changes in the chat or another tab.
        key = f"script_{world}_{piece}_{st.session_state.get('revision', 0)}_{hash(view['script'])}"
        with st.container(key="editor"):
            st.text_area("Script", text, height=HEIGHT, key=key, on_change=keep_draft, label_visibility="collapsed")
        st.caption("The changes above and the preview update when you click outside the editor (or press Ctrl+Enter).")
        if view["clips"]:
            st.markdown(f"**Clips** (as saved, {sum(clip['seconds'] for clip in view['clips'])} s in all; lengths are "
                        "set on the Video page)")
            for clip in view["clips"]:
                spoken = f" · lines take ~{clip['spoken_seconds']:g} s" if clip["spoken_seconds"] else ""
                shots = ui.plural(len(clip["shots"]), "shot")
                st.caption(f"{clip['number']}. **{ui.md(clip['title'])}** · {shots} · "
                           f"{clip['seconds']} s{spoken}")
    with cheat_sheet:
        st.markdown("**Cheat sheet**")
        st.caption("Copy a block with the icon at its top right. A blank line goes between blocks.")
        with st.container(height=HEIGHT - 60, border=False):
            for label, snippet in CHEAT_SHEET:
                st.caption(label)
                st.code(snippet, language=None, wrap_lines=True)
            st.caption("Full syntax: fountain.io/syntax")


def read() -> None:
    """The screenplay as it reads, unsaved edits included."""
    with st.columns([1, 4, 1])[1].container(border=True):
        st.html("<div class='fountain'>" + "".join(
            f"<p class='{element['type']}'>{html.escape(element['text'])}</p>" for element in preview["elements"])
            + "</div>")


view = ui.pick_piece()
world, piece = view["world"], view["piece"]
text = st.session_state.drafts.get((world, piece), view["script"])
unsaved = text != view["script"]
preview = api.preview_script(world=world, piece=piece, text=text)
changes = preview["changes"]
sidebar()
picked_view = bar()
ui.show_notice()
ui.needs_ids(view)
if picked_view == "Write":
    write()
else:
    read()
