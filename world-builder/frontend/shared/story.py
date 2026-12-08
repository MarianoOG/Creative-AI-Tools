"""Helpers shared by the Script, Storyboard and Video pages: the piece picker, tag pickers, frame rendering, the
Check results and the export."""

from __future__ import annotations

import csv
import io
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import streamlit as st

import api
from shared.state import notify

#: Script field -> the asset type its names refer to.
REFERENCE_FIELDS = {'characters': 'character', 'locations': 'location', 'objects': 'object'}

#: How many frames render at once. Provider rate limits are the ceiling.
PARALLEL_RENDERS = 4

#: Characters escaped when script text is shown as Markdown.
MARKDOWN_SPECIAL = set("\\`*_{}[]<>()#+-.!|$~")


def piece_url(world: str, piece: str) -> str:
    return f"/worlds/{world}/pieces/{piece}"


def shots_in_order(script: Dict) -> List[Tuple[Dict, Dict]]:
    """Every shot that has an id (a shot added outside the app has none until the script is saved or reprocessed)."""
    return [(scene, shot) for scene in script['scenes'] for shot in scene['shots'] if shot['id']]


def shot_label(scene: Dict, shot: Dict) -> str:
    """``2.3``: the third shot of the second scene, as the script reads now."""
    return f"{scene['number']}.{shot['number']}"


def excerpt(text: str, limit: int = 140) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit - 3].rstrip() + "..."


def md(text: str) -> str:
    """``text`` shown as written: Markdown and LaTeX characters escaped."""
    return "".join("\\" + char if char in MARKDOWN_SPECIAL else char for char in text)


def price_label(usd: Optional[float]) -> str:
    """The price for a button. The dollar sign is escaped, as two in one label would render as LaTeX."""
    if usd is None:
        return "price varies"
    amount = f"{usd:.3f}"
    return f"~\\${amount[:-1] if amount.endswith('0') else amount}"  # 0.050 -> 0.05, 0.015 stays


@st.cache_data(show_spinner=False, max_entries=4)
def build_zip(files: Tuple[Tuple[str, str], ...], texts: Tuple[Tuple[str, str], ...] = ()) -> bytes:
    """A zip of ``(name in the zip, data-relative path)`` pairs, plus ``(name, text)`` files written as they are.
    Cached on its arguments; the paths change with every render."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_STORED) as archive:  # images and videos are already compressed
        for name, path in files:
            archive.write(api.file_path(path), name)
        for name, text in texts:
            archive.writestr(name, text)
    return buffer.getvalue()


def frame_name(scene: Dict, shot: Dict, path: str) -> str:
    """``01_03_a3f9c2.jpg``: scene, shot and shot id, so the files sort as the piece runs."""
    return f"{scene['number']:02}_{shot['number']:02}_{shot['id']}{Path(path).suffix}"


def frame_files(script: Dict) -> Tuple[Tuple[str, str], ...]:
    """Every shot's frame, named in story order."""
    return tuple((frame_name(scene, shot, shot['final_path']), shot['final_path'])
                 for scene, shot in shots_in_order(script) if shot.get('final_path'))


def clip_name(clip: Dict) -> str:
    """``03_a3f9c2.mp4``: the clip's number and id, so the files sort as the piece runs."""
    return f"{clip['number']:02}_{clip['id']}{Path(clip['video_path']).suffix}"


def clip_files(script: Dict) -> Tuple[Tuple[str, str], ...]:
    return tuple((clip_name(clip), clip['video_path']) for clip in script['clips'] if clip['video_path'])


def clips_csv(script: Dict) -> str:
    """The piece as a timeline, one row per clip in order: where it starts, how long it runs, its file in the
    export (empty while it has none: a gap) and its text."""
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["clip", "title", "start_s", "length_s", "file", "up_to_date", "text"])
    start = 0
    for clip in script['clips']:
        writer.writerow([clip['number'], clip['title'], start, clip['duration'],
                         clip_name(clip) if clip['video_path'] else "", not clip['video_stale'] and
                         bool(clip['video_path']), clip['text']])
        start += clip['duration']
    return buffer.getvalue()


def assets_csv(script: Dict, kinds: Dict[str, str]) -> str:
    """What the last checks said to build outside the video model (voice-over, on-screen text, motion graphics,
    footage, music, sound effects) and the assets the world is missing, one row each, by clip or scene."""
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["where", "kind", "what"])
    units = ([(f"clip {clip['number']}: {clip['title']}", clip['check']) for clip in script['clips']]
             or [(f"scene {scene['number']}: {scene['heading']}", scene['check']) for scene in script['scenes']])
    for where, check in units:
        assets = (check or {}).get('assets') or {}
        for item in assets.get('build_elsewhere', []):
            writer.writerow([where, kinds.get(item['kind'], item['kind']), item['what']])
        for item in assets.get('missing_assets', []):
            writer.writerow([where, f"missing {item['type']}", f"{item['name']}: {item['description']}"])
    return buffer.getvalue()


def generate_frames(world: str, piece: str, shots: List[Tuple[str, str]], provider: str, container=st) -> None:
    """Render each ``(label, shot id)``'s frame, ``PARALLEL_RENDERS`` at a time, then leave a notice for the rerun.

    Only the requests run in worker threads: Streamlit calls must stay on the
    script's own thread, so progress is written here as each render lands. ``container`` is where the progress
    shows: under the button that started it.
    """
    warnings = []
    with container.status(f"Generating {len(shots)} frame(s), {PARALLEL_RENDERS} at a time...",
                          expanded=True) as status:
        with ThreadPoolExecutor(max_workers=PARALLEL_RENDERS) as pool:
            futures = {
                pool.submit(api.post, f"{piece_url(world, piece)}/shots/{shot_id}/generate",
                            json={'provider': provider}): f"shot {label}"
                for label, shot_id in shots
            }
            for done, future in enumerate(as_completed(futures), start=1):
                try:
                    future.result()
                    status.write(f"`{futures[future]}` done ({done}/{len(shots)}).")
                except api.ApiError as exc:
                    warnings.append(f"{futures[future]}: {exc}")
                    status.write(f"`{futures[future]}` failed ({done}/{len(shots)}).")
    if warnings:
        notify('warning', f"Generated {len(shots) - len(warnings)} of {len(shots)} frame(s). Failed: "
               + "; ".join(warnings))
    else:
        notify('success', f"Generated {len(shots)} frame(s).")


def save_setting(world: str, piece: str, path: str, field: str, key: str, wrap=None) -> None:
    """Save one setting of a shot, scene or clip (``path`` such as ``shots/a1b2c3``) as picked in widget ``key``.
    Runs as the widget's on_change."""
    value = st.session_state[key]
    try:
        api.patch(f"{piece_url(world, piece)}/{path}", json={field: wrap(value) if wrap else value})
    except api.ApiError as exc:
        st.session_state.notice = ('error', f"Could not save it: {exc}")


def pick_piece(world: str, container=st) -> Optional[str]:
    """The piece select box, drawn in ``container`` (the page, or ``st.sidebar``). Remembers the choice in
    ``current_piece``."""
    pieces = api.get(f"/worlds/{world}/pieces")['pieces']
    if not pieces:
        st.info(f"No pieces in **{world}** yet. Create one from the Pieces view of the World page.")
        if st.button("Go to the World page"):
            st.switch_page("pages/world.py")
        return None
    names = [piece['name'] for piece in pieces]
    labels = {piece['name']: f"{piece['title']} · {piece['type']}" for piece in pieces}
    current = st.session_state.current_piece if st.session_state.current_piece in names else names[0]
    st.session_state.current_piece = container.selectbox(
        "Piece", names, index=names.index(current), format_func=labels.get)
    return st.session_state.current_piece


def asset_names(world: str) -> Dict[str, List[str]]:
    """Script field -> every reference of that type in the world (``name``, then each ``name:variation``), for the
    tag pickers. An asset with no image yet is listed too."""
    names = {}
    for field, asset_type in REFERENCE_FIELDS.items():
        assets = api.get("/assets", world=world, asset_type=asset_type)['assets']
        names[field] = [
            ref
            for asset in assets
            # The preferred variation is the bare name, so it is not listed a second time by its own name.
            for ref in [asset['name'], *(variation['ref'] for variation in asset['variations']
                                         if variation['name'] != asset.get('preferred'))]
        ]
    return names


def reference_label(reference: str) -> str:
    """``fox:older`` reads as ``fox · older``; a bare name is the asset's preferred image."""
    return reference.replace(":", " · ", 1) if ":" in reference else f"{reference} (preferred)"


def tag_picker(label: str, options: List[str], current: List[str], key: str, on_change, args: tuple) -> None:
    # Keep names whose asset is gone, so a save never drops them silently.
    choices = options + [name for name in current if name not in options]
    st.multiselect(label, choices, default=current, format_func=reference_label, key=key,
                   on_change=on_change, args=args)


def location_picker(world: str, piece: str, scene: Dict, options: List[str], key: str) -> None:
    """A scene has one location (or none yet)."""
    current = scene['locations'][0] if scene['locations'] else None
    choices = options + ([current] if current and current not in options else [])
    st.selectbox("Location", choices, index=choices.index(current) if current else None, key=key,
                 format_func=reference_label, placeholder="Pick the location",
                 on_change=save_setting,
                 args=(world, piece, f"scenes/{scene['id']}", 'locations', key, lambda v: [v] if v else []))


def run_check(world: str, piece: str, unit: str, unit_id: str, what: str) -> None:
    """Run the Check of a clip (``unit`` ``clips``) or scene (``scenes``) and leave a notice for the rerun."""
    with st.spinner(f"Checking {what}: tags, what the text leaves out, missing assets..."):
        try:
            result = api.post(f"{piece_url(world, piece)}/{unit}/{unit_id}/check")
        except api.ApiError as exc:
            notify('error', f"The check failed: {exc}")
            return
    if result.get('warning'):
        notify('warning', f"Checked {what}, but part of the check failed: {result['warning']}")
    notify('success', f"Checked {what}.")


def render_check(check: Optional[Dict], checks: List[str], kinds: Dict[str, str], unit: str) -> None:
    """What the last current check said: what the text does not say yet (``checks``, ticked or crossed), the
    assets the world is missing and what to build elsewhere. ``check`` is ``None`` when there is none, or the text
    changed since."""
    if check is None:
        st.caption(f":material/fact_check: Not checked, or the {unit} changed since its last check.")
        return
    if checks and check.get('missing') is None:
        st.caption("What the text leaves out was not asked (see the warning below).")
    elif checks:
        missing = set(check['missing'])
        st.markdown("  \n".join(f":red[:material/close:] {item}" if item in missing
                                else f":green[:material/check:] :gray[{item}]" for item in checks))
    assets = check.get('assets')
    if assets is None:
        st.caption("The asset list was not made (see the warning when it ran).")
    else:
        if assets['missing_assets']:
            st.markdown("**Missing assets**  \n" + "  \n".join(
                f"- :orange-badge[{item['type']}] **{md(item['name'])}**: {md(item['description'])}"
                for item in assets['missing_assets']))
        if assets['build_elsewhere']:
            st.markdown("**Build elsewhere**  \n" + "  \n".join(
                f"- :blue-badge[{kinds.get(item['kind'], item['kind'])}] {md(item['what'])}"
                for item in assets['build_elsewhere']))
        if not assets['missing_assets'] and not assets['build_elsewhere']:
            st.caption("No missing assets, nothing to build elsewhere.")
    for warning in check.get('warnings') or []:
        st.caption(f":material/warning: {md(warning)}")


#: How often the activity panel asks the backend what is rendering.
ACTIVITY_SECONDS = 5


def _ago(seconds: int) -> str:
    return f"{seconds} s" if seconds < 60 else f"{seconds // 60} min {seconds % 60:02} s"


def active_renders(world: str, piece: Optional[str] = None) -> List[Dict]:
    """What is rendering in ``world`` now (only ``piece``'s, if given), oldest first."""
    try:
        renders = api.get(f"/worlds/{world}/renders")['renders']
    except api.ApiError:
        return []
    return [render for render in renders if piece is None or render.get('piece') == piece]


def render_key(render: Dict) -> Tuple:
    return render.get('piece'), render.get('kind'), render.get('unit')


@st.fragment(run_every=ACTIVITY_SECONDS)
def render_activity(world: str, piece: Optional[str] = None) -> None:
    """A panel of what is rendering (in the piece, or else the whole world), updated every few seconds, with an X
    to hide it until something new starts. When a render finishes, the page reloads to show it."""
    renders = active_renders(world, piece)
    keys = {render_key(render) for render in renders}
    state = f"activity_{world}_{piece}"
    before = st.session_state.get(state, set())
    st.session_state[state] = keys
    if before - keys:  # something finished: show its result
        st.rerun(scope='app')
    dismissed = st.session_state.setdefault(f"{state}_hidden", set())
    if not renders or keys <= dismissed:
        return
    with st.container(border=True):
        text_col, close_col = st.columns([12, 1], vertical_alignment='top')
        lines = [f":material/progress_activity: **{md(render['what'])}** · {_ago(render['seconds'])}"
                 for render in renders]
        text_col.markdown(f"**Rendering now** ({len(renders)})  \n" + "  \n".join(lines))
        text_col.caption("Each runs as soon as it is asked for; nothing waits in a queue. This page reloads when "
                         "one finishes.")
        if close_col.button("", icon=":material/close:", key=f"{state}_close", help="Hide until something new "
                            "starts rendering"):
            dismissed.update(keys)
            st.rerun(scope='fragment')
