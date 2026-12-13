"""Script: the piece as a Fountain screenplay, written in plain text.

A bar at the top stays on screen as the page scrolls: it picks the view, says
what saving would change, opens the problems (syntax in the editor's text,
names the world does not have) and has Save and Discard. The views:

- **Write**: the editor, with a cheat sheet of plain Fountain to copy from and,
  for a video piece, its clips as the text cuts them.
- **Preview**: the screenplay as it reads, unsaved edits included.

Plain Fountain, nothing more. In a video piece, the sections (``# Title``) cut
it into clips: each is one video of up to 30 seconds, made on the Video page.
With no sections, the whole piece is one clip. In a still piece, each shot (a
paragraph of action) becomes one picture.

The app's own notes (ids, tags) are kept in the file but never shown in the
editor, so they cannot be deleted by accident. Saving calls no model: tags and
checks come from the Check button, right before generating. Every save keeps
the previous script as a version, restorable from the sidebar; Reprocess gives
ids to what a file edited in another app added.
"""

from __future__ import annotations

import html
from typing import Dict, List

import streamlit as st

import api
from shared.state import notify, show_notice
from shared.story import excerpt, pick_piece, piece_url
from shared.ui import plural, top_bar, view_body, view_picker
from shared.worlds import render_world_switcher

EDITOR_HEIGHT = 640

#: The views, with their icons, in the order the bar shows them.
VIEWS = {"Write": ":material/edit_note:", "Preview": ":material/article:"}

PAGE_CSS = """
<style>
/* Screenplays are written in a monospaced font; this page's only text area is the editor. */
.stTextArea textarea { font-family: 'Courier Prime', 'Courier New', monospace; font-size: 15px; line-height: 1.5; }
</style>
"""

#: Fountain to copy, as (what it is, how it is written). General on purpose: syntax, not story.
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

#: How each preview element is drawn.
PREVIEW_CSS = """
<style>
.fountain { font-family: "Courier Prime", "Courier New", monospace; font-size: 15px; line-height: 1.5; padding: 16px 24px; }
.fountain p { margin: 0 0 12px 0; white-space: pre-wrap; }
.fountain .title { text-align: center; font-weight: bold; text-transform: uppercase; margin-top: 8px; }
.fountain .title_field { text-align: center; opacity: 0.8; }
.fountain .heading { font-weight: bold; text-transform: uppercase; margin-top: 24px; }
.fountain .synopsis { opacity: 0.6; font-style: italic; }
.fountain .section { opacity: 0.6; }
.fountain .character { margin: 12px 0 0 38%; text-transform: uppercase; }
.fountain .parenthetical { margin: 0 0 0 31%; }
.fountain .dialogue { margin: 0 20% 12px 22%; }
.fountain .transition { text-align: right; text-transform: uppercase; }
.fountain .centered { text-align: center; }
.fountain .character + .dialogue, .fountain .character + .parenthetical, .fountain .parenthetical + .dialogue { margin-top: 0; }
</style>
"""


def changes_line(summary: Dict) -> str:
    """``+1 scene · −2 shots · 3 shots modified`` (empty if nothing changed)."""
    scenes, shots = summary['scenes'], summary['shots']
    parts = []
    for count, sign, noun in ((scenes['added'], "+", "scene"), (scenes['removed'], "−", "scene"),
                              (shots['added'], "+", "shot"), (shots['removed'], "−", "shot")):
        if count:
            parts.append(f"{sign}{plural(count, noun)}")
    if scenes['modified']:
        parts.append(f"{plural(scenes['modified'], 'scene')} modified")
    if shots['modified']:
        parts.append(f"{plural(shots['modified'], 'shot')} modified")
    if shots['moved']:
        parts.append(f"{plural(shots['moved'], 'shot')} moved")
    return " · ".join(parts)


def files_line(counts: Dict) -> str:
    return plural(counts['frames'], "frame") if counts.get('frames') else ""


@st.dialog("Save the script?")
def confirm_save(world: str, piece: str, text: str, summary: Dict) -> None:
    """List what changes, removals first, and save only on Confirm."""
    if summary['scenes']['removed'] or summary['shots']['removed']:
        removed = []
        if summary['scenes']['removed']:
            removed.append(plural(summary['scenes']['removed'], "scene"))
        if summary['shots']['removed']:
            removed.append(plural(summary['shots']['removed'], "shot"))
        note = f" Their {files_line(summary['unlinked'])} stay on disk, unlinked." if files_line(summary['unlinked']) else ""
        st.warning(f"Removes {' and '.join(removed)}.{note}", icon=":material/delete:")
    st.markdown(f"**Changes:** {changes_line(summary)}")
    if files_line(summary['stale']):
        st.caption(f"{files_line(summary['stale'])} will be flagged as out of date, as their shots changed.")
    st.caption("The current script is kept as a version you can restore from the sidebar.")
    confirm_col, cancel_col = st.columns(2)
    if cancel_col.button("Cancel", width='stretch'):
        st.rerun()
    if confirm_col.button("Save", type="primary", width='stretch'):
        with st.spinner("Saving..."):
            try:
                result = api.put(f"{piece_url(world, piece)}/text", json={'text': text})
            except api.ApiError as exc:
                st.error(str(exc))
                return
        st.session_state.drafts.pop((world, piece), None)
        st.session_state.script_revision += 1
        notify('success', f"Saved: {changes_line(result['summary'])}.")


@st.dialog("Reprocess the file?")
def confirm_reprocess(world: str, piece: str) -> None:
    """For a file edited in another app: give ids to the sections, scenes and shots it added. Nothing else changes."""
    plan = api.get(f"{piece_url(world, piece)}/reprocess")
    if not plan['ids']:
        st.success("Nothing to fill in: every section, scene and shot has its id.")
        return
    st.markdown(f"Reprocessing will give {plural(plan['ids'], 'new section, scene or shot')} an id.")
    if plan['unlinked']:
        st.caption(f"{plural(plan['unlinked'], 'shot')} with frames are no longer in the script. Their files stay "
                   "unlinked; restore an older version to link them again.")
    if st.button("Reprocess", type="primary"):
        api.post(f"{piece_url(world, piece)}/reprocess")
        st.session_state.drafts.pop((world, piece), None)
        st.session_state.script_revision += 1
        notify('success', "Reprocessed the file.")


def render_sidebar(world: str, piece: str, view: Dict, options: Dict) -> None:
    url = piece_url(world, piece)
    with st.sidebar:
        key = f"ratio_{world}_{piece}"
        ratios = options['aspect_ratios']
        st.selectbox(
            "Aspect ratio", ratios, index=ratios.index(view['aspect_ratio']), key=key,
            help="Every frame and clip of the piece uses this aspect ratio.",
            on_change=lambda: api.patch(url, json={'aspect_ratio': st.session_state[key]}),
        )
        type_key = f"type_{world}_{piece}"
        types = list(options['piece_types'])
        st.selectbox(
            "Type", types, index=types.index(view['type']), key=type_key, format_func=options['piece_types'].get,
            help="Video: clips (one per section) made on the Video page. Still: one picture per shot, made on the "
                 "Storyboard page. Nothing made for the other type is lost when you switch.",
            on_change=lambda: api.patch(url, json={'type': st.session_state[type_key]}),
        )
        if st.button("Reprocess file", icon=":material/sync:", width='stretch',
                     help="After editing script.fountain in another app: give ids to what it added."):
            confirm_reprocess(world, piece)
        versions = api.get(f"{url}/versions")['versions']
        with st.popover("Versions", icon=":material/history:", width='stretch', disabled=not versions):
            st.caption("The script as it was before each save, newest first. Restoring one links the frames of "
                       "the shots it brings back.")
            chosen = st.selectbox("Version", [v['name'] for v in versions],
                                  format_func=lambda name: next(v['saved_at'] for v in versions if v['name'] == name)
                                  .replace("T", " ").replace("+00:00", " UTC"))
            if chosen:
                st.code(api.get(f"{url}/versions/{chosen}")['text'], language=None, height=260)
                st.caption("Restoring keeps the current script as a version too, so it can be undone.")
                if st.button("Restore this version", icon=":material/restore:"):
                    api.post(f"{url}/versions/restore", json={'version': chosen})
                    st.session_state.drafts.pop((world, piece), None)
                    st.session_state.script_revision += 1
                    notify('success', "Restored the version.")


def unsaved_text(world: str, piece: str, view: Dict) -> str:
    """The editor's text: the unsaved draft if there is one, else the saved script."""
    return st.session_state.drafts.get((world, piece), view['text'])


def render_checks(lint: List[Dict], problems: List[Dict], text: str, column) -> None:
    """One button that opens the script's problems: its syntax (in the editor's text) and who speaks without being
    a character of the world (as saved). Tags are not written here: an unknown one is fixed on the Storyboard."""
    count = len(lint) + len(problems)
    if not count:
        column.caption(":material/check: Script OK", help="No syntax problems, and everyone who speaks is a "
                       "character of this world.")
        return
    lines = text.split("\n")
    with column.popover(plural(count, 'problem'), icon=":material/warning:", width='stretch'):
        if lint:
            st.markdown("**Syntax**")
            for item in lint:
                quoted = excerpt(lines[item['line']], 60) if item['line'] < len(lines) else ""
                st.markdown(f"- Line {item['line'] + 1} `{quoted}`: {item['message']}")
        if problems:
            st.markdown("**Characters** (as saved)")
            for problem in problems:
                st.markdown(f"- Line {problem['line'] + 1}: {problem['message']}")


def render_bar(world: str, piece: str, view: Dict, text: str, preview: Dict) -> None:
    """The view picker, what saving would change, the problems, Save and Discard: one row that stays on screen."""
    summary = preview['summary']
    unsaved = text != view['text']
    with top_bar():
        view_col, changes_col, checks_col, save_col, discard_col = st.columns(
            [3.2, 4, 1.6, 1.1, 1.1], vertical_alignment='center')
        view_picker(VIEWS, 'script_view', view_col)
        if summary['changed']:
            changes_col.markdown(f"**Unsaved:** {changes_line(summary)}")
        elif unsaved:
            changes_col.caption("Unsaved: only spacing or notes changed.")
        else:
            changes_col.caption("No unsaved changes.")
        render_checks(preview['lint'], view['problems'], text, checks_col)
        if save_col.button("Save", type="primary", width='stretch', disabled=not unsaved,
                           icon=":material/save:"):
            confirm_save(world, piece, text, summary)
        if discard_col.button("Discard", width='stretch', disabled=not unsaved, help="Go back to the saved script."):
            st.session_state.drafts.pop((world, piece), None)
            st.session_state.script_revision += 1
            st.rerun()


def render_write(world: str, piece: str, view: Dict) -> None:
    """The editor, with the cheat sheet in a narrower column beside it."""
    drafts = st.session_state.drafts
    key = f"editor_{world}_{piece}_{st.session_state.script_revision}"

    def keep_draft() -> None:
        drafts[(world, piece)] = st.session_state[key]

    editor_col, cheat_col = st.columns([5, 2], gap='medium')
    with editor_col:
        st.text_area(
            "Script", value=unsaved_text(world, piece, view), height=EDITOR_HEIGHT, key=key,
            on_change=keep_draft, label_visibility='collapsed',
        )
        st.caption("The changes above and the other views update when you click outside the editor "
                   "(or press Ctrl+Enter).")
        render_outline(view)
    with cheat_col:
        render_cheat_sheet()


def render_outline(view: Dict) -> None:
    """A video piece's clips as saved: each section's shots, length and price."""
    if view['type'] != "video" or not view['clips']:
        return
    lines = []
    for clip in view['clips']:
        spoken = f" · lines take ~{clip['spoken_seconds']:g} s" if clip['spoken_seconds'] else ""
        lines.append(f"{clip['number']}. **{clip['title']}** · {plural(clip['shot_count'], 'shot')} · "
                     f"{clip['duration']} s{spoken}")
    total = sum(clip['duration'] for clip in view['clips'])
    st.markdown(f"**Clips** (as saved, {total} s in all; lengths are set on the Video page)  \n" + "  \n".join(lines))


def render_preview(elements: List[Dict], unsaved: bool) -> None:
    """The screenplay as it reads, on a page of readable width."""
    _, page_col, _ = st.columns([1, 4, 1])
    with page_col:
        if unsaved:
            st.caption("Includes your unsaved edits.")
        body = "".join(f"<p class='{element['type']}'>{html.escape(element['text'])}</p>" for element in elements)
        with st.container(border=True):
            st.html(PREVIEW_CSS + f"<div class='fountain'>{body}</div>")


def render_cheat_sheet() -> None:
    st.markdown("**Cheat sheet**")
    st.caption("Copy a block with the icon at its top right. A blank line goes between blocks.")
    with st.container(height=EDITOR_HEIGHT - 60, border=False):
        for label, snippet in CHEAT_SHEET:
            st.caption(label)
            st.code(snippet, language=None, wrap_lines=True)
        st.caption("Full syntax: fountain.io/syntax")


def render_notices(view: Dict) -> None:
    """Missing ids, which need a step from the sidebar. (Removed shots' frames are warned about before the save, and
    can be linked again from Versions: no lasting notice.)"""
    if view['needs_ids']:
        st.info(f"{plural(view['needs_ids'], 'scene or shot')} in the file have no id yet (added in another app?). "
                "Use **Reprocess file** in the sidebar.", icon=":material/sync:")


def main() -> None:
    world, _ = render_world_switcher()
    st.html(PAGE_CSS)
    piece = pick_piece(world, st.sidebar)
    if not piece:
        return
    view = api.get(piece_url(world, piece))
    render_sidebar(world, piece, view, api.options())
    text = unsaved_text(world, piece, view)
    preview = api.post(f"{piece_url(world, piece)}/preview", json={'text': text})
    render_bar(world, piece, view, text, preview)
    show_notice()
    render_notices(view)
    with view_body('script_view', st.session_state.script_view):
        if st.session_state.script_view == "Preview":
            render_preview(preview['elements'], text != view['text'])
        else:
            render_write(world, piece, view)


main()
