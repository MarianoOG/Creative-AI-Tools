"""Video: a video piece's clips, each checked and then made in one render.

A clip is one section of the script (``# Title``; with no sections, the whole
piece), one multi-shot video that cuts between its shots as its text goes. It
is made by MAGI-2 at 1080p in the piece's aspect ratio, from:

- its **text**: scene headings and summaries and each shot's action (dialogue
  is never sent: no voices),
- its **reference images**, at most 10: the preferred (or tagged) image of
  every character and object tagged on its shots and of its scenes' locations,
  then its shots' key frames (from the Storyboard; untick one to leave it out),
- its **length**: 4 to 30 seconds, paid per second,
- the world's style.

Each clip is a card: its text and length, its references, then **Check** and
**Generate**. Check runs Jev and Gemini at once: Jev adds the tags it finds
(never removing one: remove them on the Storyboard) and says what the text
does not say yet; Gemini lists the assets the world lacks and what to build
elsewhere (voice-over, on-screen text, motion graphics, footage, music, sound
effects). Generate is enabled once the clip has a check of its current text.
A new render replaces the clip's video in the app; the old file stays on disk.

Export clips (sidebar) zips every video, named in order, with ``clips.csv``
(the timeline) and ``assets.csv`` (what the checks said to build elsewhere).
"""

from __future__ import annotations

from typing import Dict, List, Optional, Tuple

import streamlit as st

import api
from shared.state import notify, show_notice
from shared.story import (
    active_renders, assets_csv, build_zip, clip_files, clips_csv, md, pick_piece, piece_url, render_activity,
    render_check, render_key, run_check, save_setting, shot_label,
)
from shared.ui import plural, top_bar
from shared.worlds import render_world_switcher

#: Reference thumbnails per row.
REFERENCE_COLUMNS = 5

KIND_BADGES = {'character': ":blue-badge[character]", 'location': ":green-badge[location]",
               'object': ":gray-badge[object]", 'keyframe': ":violet-badge[key frame]"}


def money(usd: float) -> str:
    """A price for a label. The dollar sign is escaped, as two in one label would render as LaTeX."""
    return f"\\${usd:.2f}"


def render_references(world: str, piece: str, clip: Dict, shots: Dict[str, Tuple[Dict, Dict]],
                      limit: int) -> None:
    """The images sent with the clip, in the order they are sent, then the key frames left out."""
    references = clip['references']
    count = f"{len(references)} of {limit}"
    st.markdown(f"**References** · :red[{count}: too many]" if len(references) > limit
                else f"**References** · {count}")
    for start in range(0, len(references), REFERENCE_COLUMNS):
        for column, ref in zip(st.columns(REFERENCE_COLUMNS), references[start:start + REFERENCE_COLUMNS]):
            with column:
                st.image(str(api.file_path(ref['path'])), width='stretch')
                st.caption(f"{KIND_BADGES.get(ref['kind'], '')} {md(ref['label'])}")
                if ref['kind'] == "keyframe":
                    st.button("Leave out", key=f"drop_{clip['id']}_{ref['ref']}", icon=":material/remove:",
                              on_click=set_keyframe, args=(world, piece, ref['ref'], False), width='stretch')
    if not references:
        st.caption("No images to send yet: tag the shots and scenes (Storyboard, or Check), and give each tagged "
                   "asset an image.")
    if clip['without_image']:
        st.caption(":material/image_not_supported: Tagged but with no image, so not sent: "
                   + ", ".join(clip['without_image']))
    left_out = [shots[shot_id] for shot_id in clip['shots'] if shot_id in shots
                and shots[shot_id][1].get('final_path') and not shots[shot_id][1]['keyframe']]
    if left_out:
        st.caption("Key frames left out:")
        for start in range(0, len(left_out), REFERENCE_COLUMNS):
            for column, (scene, shot) in zip(st.columns(REFERENCE_COLUMNS), left_out[start:start + REFERENCE_COLUMNS]):
                column.button(f"Send shot {shot_label(scene, shot)}", key=f"add_{clip['id']}_{shot['id']}",
                              icon=":material/add:", on_click=set_keyframe, args=(world, piece, shot['id'], True),
                              width='stretch')


def set_keyframe(world: str, piece: str, shot_id: str, value: bool) -> None:
    try:
        api.patch(f"{piece_url(world, piece)}/shots/{shot_id}", json={'keyframe': value})
    except api.ApiError as exc:
        st.session_state.notice = ('error', f"Could not change the key frame: {exc}")


def next_step(clips: List[Dict], max_references: int, busy: Dict[str, Dict]) -> Optional[Tuple[str, str]]:
    """The page's one main action, as (clip id, ``check`` or ``generate``): the first clip that still needs
    a check, or else the first checked one whose video is missing or out of date. None when nothing waits."""
    for clip in clips:
        if not clip['shot_count'] or busy.get(clip['id']):
            continue
        if clip['check'] is None:
            return clip['id'], "check"
        if (not clip['video_path'] or clip['video_stale']) and len(clip['references']) <= max_references:
            return clip['id'], "generate"
    return None


def render_clip(world: str, piece: str, clip: Dict, shots: Dict, options: Dict, busy: Dict[str, Dict],
                lead: str = "") -> None:
    """One clip as a card. Check and Generate run right under their buttons, so their progress shows there.
    ``busy`` is what is rendering for this piece now, by kind (``video``, ``check``). ``lead`` names the
    button that is the page's main action (``check`` or ``generate``), if it is in this clip: only that one
    takes the accent."""
    video = options['video']
    with st.container(border=True):
        title_col, length_col = st.columns([4, 1], vertical_alignment='bottom')
        title_col.markdown(f"### {clip['number']}. {md(clip['title'])}")
        title_col.caption(f"{plural(clip['shot_count'], 'shot')} in {plural(len(clip['scenes']), 'scene')}"
                          + (f" · its lines take ~{clip['spoken_seconds']:g} s to say" if clip['words'] else ""))
        key = f"length_{world}_{piece}_{clip['id']}_{clip['duration']}"
        length_col.selectbox("Length", video['durations'], index=video['durations'].index(clip['duration']),
                             format_func=lambda seconds: f"{seconds} s", key=key,
                             on_change=save_setting, args=(world, piece, f"clips/{clip['id']}", 'duration', key))
        text_col, video_col = st.columns([3, 2], gap='medium')
        with text_col:
            st.code(clip['text'] or "(empty)", language=None, wrap_lines=True, height=min(360, 60 + 22 * (
                clip['text'].count("\n") + 1)))
        with video_col:
            if clip['video_path']:
                st.video(str(api.file_path(clip['video_path'])))
                if clip['video_stale']:
                    st.warning("Its text, length or references changed after this video.",
                               icon=":material/sync_problem:")
            else:
                st.info("No video yet.", icon=":material/pending:")
        render_references(world, piece, clip, shots, video['max_references'])

        check_col, results_col = st.columns([1, 3], gap='medium')
        with check_col:
            current = clip['check'] is not None
            if st.button("Check again" if current else "Check", icon=":material/fact_check:",
                         key=f"check_{clip['id']}", type="primary" if lead == "check" else "secondary", width='stretch',
                         disabled=not clip['shot_count'],
                         help="Jev tags the shots and says what the text does not say yet; Gemini lists missing "
                              "assets and what to build elsewhere. A few seconds, nearly free."):
                run_check(world, piece, "clips", clip['id'], f"clip {clip['number']}")
            too_many = len(clip['references']) > video['max_references']
            label = "Regenerate" if clip['video_path'] else "Generate"
            if 'video' in busy:
                st.info(f"Rendering · started {busy['video']['seconds'] // 60} min {busy['video']['seconds'] % 60:02} s "
                        "ago. This page reloads when it is done.", icon=":material/progress_activity:")
            elif st.button(f"{label} · {money(clip['price'])}", icon=":material/auto_awesome:",
                         key=f"generate_{clip['id']}", type="primary" if lead == "generate" else "secondary",
                         width='stretch', disabled=not current or too_many or not clip['shot_count'],
                         help="Check the clip first." if not current else
                         f"At most {video['max_references']} references." if too_many else
                         f"{clip['duration']} s at {money(video['usd_per_second'])} per second."):
                generate(world, piece, clip)
        with results_col:
            render_check(clip['check'], options['clip_checks'], options['elsewhere_kinds'], "clip")
        st.markdown("**Next:** " + " ".join(f"{number}. {step}" for number, step in
                                            enumerate(clip['next_steps'], start=1)))


def generate(world: str, piece: str, clip: Dict) -> None:
    with st.spinner(f"Rendering clip {clip['number']} ({clip['duration']} s)... this can take several minutes. "
                    "You can keep working in another tab."):
        try:
            api.post(f"{piece_url(world, piece)}/clips/{clip['id']}/video")
        except api.ApiError as exc:
            notify('error', f"Clip {clip['number']} failed: {exc}")
            return
    notify('success', f"Rendered clip {clip['number']}.")


def render_sidebar(world: str, piece: str, view: Dict, options: Dict) -> None:
    video = options['video']
    with st.sidebar:
        st.caption(f"**{video['name']}** at {video['resolution']} · **{money(video['usd_per_second'])} per second** "
                   f"(list price; the billed figure is logged) · {video['durations'][0]} to "
                   f"{video['durations'][-1]} s per clip · at most {video['max_references']} reference images · "
                   "no voices.")
        files = clip_files(view)
        texts = (("clips.csv", clips_csv(view)), ("assets.csv", assets_csv(view, options['elsewhere_kinds'])))
        st.download_button(
            "Export clips", data=build_zip(files, texts) if view['clips'] else b"",
            file_name=f"{world}_{piece}_clips.zip", mime="application/zip", icon=":material/download:",
            width='stretch', disabled=not view['clips'],
            help="A zip of every clip's video, named in order, with clips.csv (each clip's start, length, file and "
                 "text) and assets.csv (what the checks said to build elsewhere, and the missing assets).",
        )


def main() -> None:
    world, _ = render_world_switcher()
    piece = pick_piece(world, st.sidebar)
    if not piece:
        return
    view = api.get(piece_url(world, piece))
    options = api.options()
    if view['type'] != "video":
        show_notice()
        st.info("This is a still piece: its pictures are made on the Storyboard. Switch its type to Video on the "
                "Script page to make clips.")
        return
    render_sidebar(world, piece, view, options)
    clips = view['clips']
    done = [clip for clip in clips if clip['video_path'] and not clip['video_stale']]
    total = sum(clip['duration'] for clip in clips)
    with top_bar():
        status = [f"{len(done)} of {plural(len(clips), 'clip')} up to date", f"{total} s in all",
                  f"{money(sum(clip['price'] for clip in clips))} to render them all once"]
        st.caption(" · ".join(status))
    show_notice()
    render_activity(world, piece)
    if not any(clip['shot_count'] for clip in clips):
        st.info("This piece has no shots yet. Write them on the Script page; each section (`# Title`) is a clip.")
        return
    if view['needs_ids']:
        st.info("Some shots were added outside the app and are not in any clip yet. Reprocess the file on the "
                "Script page.")

    shots = {shot['id']: (scene, shot) for scene in view['scenes'] for shot in scene['shots'] if shot['id']}
    busy: Dict[str, Dict[str, Dict]] = {}
    for render in active_renders(world, piece):
        _, kind, unit = render_key(render)
        busy.setdefault(unit, {})[kind] = render
    lead = next_step(clips, options['video']['max_references'], busy)
    for clip in clips:
        render_clip(world, piece, clip, shots, options, busy.get(clip['id'], {}),
                    lead[1] if lead and lead[0] == clip['id'] else "")


main()
