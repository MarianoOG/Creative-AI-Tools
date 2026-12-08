"""Storyboard: a piece's frames, scene by scene, with the tags each is drawn from.

The piece, the image model and Export all frames are in the sidebar; a bar at
the top (which stays on screen as the page scrolls) says how many frames are
done and has Generate for the missing ones.

Each scene shows its location; each shot its frame, its words, the characters
and objects tagged on it and a Generate or Regenerate button with its price
(this world's average logged cost for the model, else a rough list price). A
frame is drawn from the shot's text and the images of everything tagged on it
and on its scene, in the world's style; the old file stays on disk.

- In a **still piece** the frame is the finished picture. Check a scene before
  drawing it: Jev adds the tags it finds (never removing one) and says what
  each shot's text leaves out (framing, camera angle, who is seen, emotion),
  and Gemini lists the assets the world lacks and what to make elsewhere (text
  on the page, for one).
- In a **video piece** a frame is a key frame: sent with its clip as a
  reference, unless unticked. Clips are checked on the Video page.
"""

from __future__ import annotations

from typing import Dict, List, Optional, Tuple

import streamlit as st

import api
from shared.state import show_notice
from shared.story import (
    active_renders, asset_names, build_zip, excerpt, frame_files, generate_frames, location_picker, md, pick_piece,
    piece_url, price_label, render_activity, render_check, render_key, run_check, save_setting, shot_label,
    shots_in_order, tag_picker,
)
from shared.ui import grid, plural, top_bar
from shared.worlds import render_world_switcher

#: Frames per row: two leave room for the shot's words, tags and button under each.
FRAME_COLUMNS = 2


def frame_price(world_costs: List[Dict], provider: str, estimates: Dict) -> Optional[float]:
    """What one frame costs with ``provider``: the average of this world's logged final frames by it,
    else the model's rough list price."""
    logged = [e['usd'] for e in world_costs if e['asset_type'] == "final" and e['provider'] == provider]
    return sum(logged) / len(logged) if logged else estimates.get(provider)


def render_frame_checks(shot: Dict, options: Dict) -> None:
    """A still shot's answers from its scene's last check: a tick (said), a cross (not said) or a dash (does not
    apply: emotion on a shot with no one in it)."""
    if shot['missing'] is None:
        return
    applies = bool(shot['characters'] or shot['dialogue'])
    marks = []
    for item in options['frame_checks']:
        if item in options['frame_checks_need_characters'] and not applies:
            marks.append(f":gray[:material/remove: {item}]")
        elif item in shot['missing']:
            marks.append(f":red[:material/close:] {item}")
        else:
            marks.append(f":green[:material/check:] :gray[{item}]")
    st.markdown(" · ".join(marks))


def render_shot(world: str, piece: str, view: Dict, scene: Dict, shot: Dict, names: Dict, options: Dict,
                price: Optional[float], prefix: str, provider: str, busy: set) -> None:
    """One shot's frame, words, tags and button. A click renders it right there, so its progress shows under the
    button; a frame already rendering (from another tab) says so instead."""
    label = shot_label(scene, shot)
    if shot.get('final_path'):
        st.image(str(api.file_path(shot['final_path'])), width='stretch')
    else:
        st.info(f"Shot {label}: no frame yet.")
    st.caption(f"**{label}** · {md(excerpt(shot['action']))}")
    with st.expander("Tags", expanded=not (shot['characters'] or shot['objects'])):
        for field in ('characters', 'objects'):
            # The tags are in the key, so the picker shows them anew when a check adds some.
            key = f"{prefix}_{shot['id']}_{field}_{'|'.join(shot[field])}"
            tag_picker(field.capitalize(), names[field], shot[field], key,
                       save_setting, (world, piece, f"shots/{shot['id']}", field, key))
    if view['type'] == "still":
        render_frame_checks(shot, options)
    elif shot.get('final_path'):
        key = f"{prefix}_{shot['id']}_keyframe"
        st.checkbox("Send as a key frame with its clip", value=shot['keyframe'], key=key,
                    disabled=shot['final_stale'], help="A stale frame is never sent.",
                    on_change=save_setting, args=(world, piece, f"shots/{shot['id']}", 'keyframe', key))
    warning_col, button_col = st.columns(2, vertical_alignment='center')
    if shot['final_stale']:
        warning_col.warning("The shot changed after this frame.", icon=":material/sync_problem:")
    action = "Regenerate" if shot.get('final_path') else "Generate"
    if ("frame", shot['id']) in busy:
        st.info("Rendering this frame. The page reloads when it is done.", icon=":material/progress_activity:")
    elif button_col.button(f"{action} · {price_label(price)}", key=f"final_{shot['id']}", width='stretch'):
        generate_frames(world, piece, [(label, shot['id'])], provider)


def render_scene(world: str, piece: str, view: Dict, scene: Dict, names: Dict, options: Dict,
                 price: Optional[float], prefix: str, provider: str, busy: set) -> None:
    """A scene's heading, location and (in a still piece) its Check, then its shots."""
    shots = [shot for shot in scene['shots'] if shot['id']]
    st.subheader(f"{scene['number']}. {md(scene['heading'])}")
    if scene.get('summary'):
        st.caption(md(scene['summary']))
    loc_col, check_col = st.columns([1, 2], gap='medium')
    with loc_col:
        if scene['id']:
            location_picker(world, piece, scene, names['locations'],
                            f"{prefix}_{scene['id']}_loc_{'|'.join(scene['locations'])}")
    if view['type'] == "still" and scene['id'] and shots:
        with check_col:
            current = scene['check'] is not None
            if ("check", scene['id']) in busy:
                st.info("Checking this scene...", icon=":material/progress_activity:")
            elif st.button("Check again" if current else "Check scene", icon=":material/fact_check:",
                         key=f"check_{scene['id']}", type="secondary" if current else "primary",
                         help="Before drawing: Jev tags the scene and says what each shot leaves out; Gemini lists "
                              "missing assets and what to make elsewhere. It only adds tags."):
                run_check(world, piece, "scenes", scene['id'], f"scene {scene['number']}")
            render_check(scene['check'], [], options['elsewhere_kinds'], "scene")
    for column, shot in grid(shots, FRAME_COLUMNS):
        with column:
            render_shot(world, piece, view, scene, shot, names, options, price, prefix, provider, busy)


def render_sidebar(world: str, piece: str, view: Dict, options: Dict) -> str:
    """The model (saved on the piece as soon as it changes) and Export all frames. Returns the model."""
    providers = options['final_providers']
    key = f"final_provider_{world}_{piece}"
    with st.sidebar:
        provider = st.selectbox(
            "Model", providers, index=providers.index(view['final_provider']),
            format_func=options['providers'].get, key=key, help="Renders every frame generated from here.",
            on_change=lambda: api.patch(piece_url(world, piece), json={'final_provider': st.session_state[key]}),
        )
        files = frame_files(view)
        # No "regenerate all": re-rendering every frame at once is too expensive to offer. One at a time only.
        st.download_button(
            "Export all frames", data=build_zip(files) if files else b"", file_name=f"{world}_{piece}_frames.zip",
            mime="application/zip", icon=":material/download:", width='stretch', disabled=not files,
            help="A zip of every frame, named in story order." if files else "No frames yet.",
        )
    return provider


def remove_tags(world: str, piece: str, view: Dict, tags: List[Dict]) -> None:
    """Take ``tags`` (entries of the piece's ``unknown_tags``) off their scenes and shots."""
    current = {('scene', scene['id']): scene for scene in view['scenes']}
    current.update({('shot', shot['id']): shot for scene in view['scenes'] for shot in scene['shots']})
    gone: Dict[Tuple[str, str, str], set] = {}
    for tag in tags:
        gone.setdefault((tag['scope'], tag['id'], tag['field']), set()).add(tag['name'])
    try:
        for (scope, unit, field), names in gone.items():
            kept = [name for name in current[(scope, unit)][field] if name not in names]
            api.patch(f"{piece_url(world, piece)}/{scope}s/{unit}", json={field: kept})
    except api.ApiError as exc:
        st.session_state.notice = ('error', f"Could not remove the tags: {exc}")


def render_unknown_tags(world: str, piece: str, view: Dict) -> None:
    """Tags naming an asset the world does not have (deleted, renamed outside the app, or a mistake): each with
    Remove, and Remove all."""
    tags = [tag for tag in view.get('unknown_tags', []) if tag['id']]
    if not tags:
        return
    with st.container(border=True):
        head_col, all_col = st.columns([4, 1], vertical_alignment='center')
        head_col.markdown(f":orange[:material/label_off:] **{plural(len(tags), 'tag')} not in this world.** Create "
                          "the asset on the World page, or remove the tag.")
        all_col.button("Remove all", key=f"untag_all_{piece}", width='stretch',
                       on_click=remove_tags, args=(world, piece, view, tags))
        for index, tag in enumerate(tags):
            text_col, button_col = st.columns([4, 1], vertical_alignment='center')
            text_col.markdown(f"{tag['label'].capitalize()} · {tag['field'][:-1]} **{md(tag['name'])}**")
            button_col.button("Remove", key=f"untag_{piece}_{index}", width='stretch',
                              on_click=remove_tags, args=(world, piece, view, [tag]))


def main() -> None:
    world, _ = render_world_switcher()
    piece = pick_piece(world, st.sidebar)
    if not piece:
        return
    view = api.get(piece_url(world, piece))
    options = api.options()
    provider = render_sidebar(world, piece, view, options)
    shots = shots_in_order(view)
    price = frame_price(api.get(f"/worlds/{world}/costs")['entries'], provider, options['price_estimates'])
    missing = [(shot_label(scene, shot), shot['id']) for scene, shot in shots if not shot.get('final_path')]
    stale = sum(1 for _, shot in shots if shot['final_stale'])
    noun = "picture" if view['type'] == "still" else "key frame"

    with top_bar():
        status_col, action_col = st.columns([3, 1.4], vertical_alignment='center')
        status = [f"{len(shots) - len(missing)} of {plural(len(shots), noun)} done"]
        if stale:
            status.append(f"{stale} made before their shot changed: regenerate them one at a time below")
        status_col.caption(" · ".join(status) if shots else "No shots yet.")
        total = price_label(price * len(missing) if price is not None else None)
        generate_all = action_col.button(
            f"Generate {plural(len(missing), 'frame')} · {total}" if missing else "Every shot has a frame",
            type="primary", width='stretch', disabled=not missing, icon=":material/auto_awesome:",
        )
        # Inside the bar, which stays on screen: the progress of "Generate all" shows right under its button.
        progress = st.container()
    if generate_all:
        generate_frames(world, piece, missing, provider, progress)
    show_notice()
    render_activity(world, piece)
    if not shots:
        st.info("This piece has no shots yet. Write them on the Script page.")
        return
    if view['needs_ids']:
        st.info("Some shots were added outside the app and are not shown. Reprocess the file on the Script page.")
    if view['type'] == "video":
        st.caption("Key frames are optional: a clip can be made from its tagged assets alone. A frame you make here "
                   "is sent with its clip to keep it consistent.")

    names = asset_names(world)
    prefix = f"board_{world}_{piece}"
    render_unknown_tags(world, piece, view)
    busy = {render_key(render)[1:] for render in active_renders(world, piece)}
    for scene in view['scenes']:
        if any(shot['id'] for shot in scene['shots']):
            render_scene(world, piece, view, scene, names, options, price, prefix, provider, busy)


main()
