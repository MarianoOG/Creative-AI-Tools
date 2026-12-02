"""The sidebar shared by every page (the world picker, with New world and World settings), and the model picker."""

from __future__ import annotations

from typing import Dict, Tuple

import streamlit as st

import api
from shared.state import notify, select_world
from shared.ui import plural


def _create_world() -> None:
    """New world's Create (an on_click, so it can clear the form): switch to the new world, or say why not."""
    presets = api.options()['styles']
    try:
        created = api.post("/worlds", json={'name': st.session_state.new_world_name,
                                            'style': presets.get(st.session_state.new_world_style, "")})['name']
    except api.ApiError as exc:
        st.session_state.notice = ('error', f"Could not create the world: {exc}")
        return
    select_world(created)
    st.session_state.new_world_name = ""
    st.session_state.notice = ('success', f"Created **{created}**.")


def render_new_world() -> None:
    """The New popover every page's world picker has: a name and the preset its style starts from."""
    with st.popover("New world", icon=":material/add:", width='stretch'):
        name = st.text_input("Name", placeholder="night_market", key="new_world_name",
                             help="Spaces and punctuation become underscores.")
        presets = api.options()['styles']
        st.selectbox("Start the style from", [None, *presets], key="new_world_style",
                     format_func=lambda preset: "Blank" if preset is None else preset.replace("_", " ").capitalize())
        st.button("Create", type="primary", disabled=not name.strip(), key="new_world_go", on_click=_create_world)


@st.dialog("World settings", width="large")
def world_settings(entry: Dict) -> None:
    """The current world's name, style and context behind one Save, and its delete."""
    world = entry['name']
    style = api.get(f"/worlds/{world}/style")['style']
    context = api.get(f"/worlds/{world}/context")['context']
    new_name = st.text_input("Name", value=world)
    new_style = st.text_area("Style", value=style, height=200,
                             help="Every character, object, location and frame in this world is drawn in this style.")
    if not style:
        st.caption("No style yet: generation is disabled until you write one.")
    new_context = st.text_area("Context", value=context, height=200,
                               help="Notes about this world: premise, cast, tone. Never sent to the image models.")
    changed = new_name.strip() != world or new_style.strip() != style or new_context.strip() != context
    save_col, delete_col = st.columns([5, 1])
    if save_col.button("Save", type="primary", disabled=not changed, width='stretch'):
        try:
            if new_style.strip() != style:
                api.put(f"/worlds/{world}/style", json={'style': new_style})
            if new_context.strip() != context:
                api.put(f"/worlds/{world}/context", json={'context': new_context})
            renamed = api.patch(f"/worlds/{world}", json={'name': new_name})['name']
        except api.ApiError as exc:
            st.error(str(exc))
            return
        st.session_state.current_world = renamed
        notify('success', f"Saved **{renamed}**.")
    with delete_col.popover(":material/delete:", width='stretch', help="Delete"):
        st.warning(f"Removes **{world}**, its {plural(entry['asset_count'], 'asset')} and "
                   f"{plural(entry['episode_count'], 'episode')} from the app. Its folder is kept, hidden.")
        if st.button("Delete world", icon=":material/delete:"):
            try:
                api.delete(f"/worlds/{world}")
            except api.ApiError as exc:
                st.error(str(exc))
                return
            st.session_state.current_world = None
            notify('success', f"Deleted **{world}**.")


def render_world_switcher() -> Tuple[str, Dict]:
    """Draw the picker, with New world and World settings beside it, and return the active world plus the
    ``/worlds`` payload.

    The selectbox has no ``key`` so pages can assign ``current_world`` freely (after a create, rename or delete).
    """
    payload = api.get("/worlds")
    worlds = [world["name"] for world in payload["worlds"]]
    current = st.session_state.current_world
    if current not in worlds:
        fallback = api.options()['default_world']
        current = st.session_state.current_world = fallback if fallback in worlds else worlds[0]

    with st.sidebar:
        # The world's actions on one row above the picker: New world wide, the settings gear beside it.
        with st.container(key="world_actions"):  # styled in app.py: one line, one height
            new_col, settings_col = st.columns([4, 1], gap='small')
            with new_col:
                render_new_world()
            open_settings = settings_col.button("", icon=":material/settings:", help="World settings",
                                                width='stretch')
        chosen = st.selectbox("World", worlds, index=worlds.index(current))
        if open_settings:
            world_settings(next(entry for entry in payload['worlds'] if entry['name'] == chosen))

    if chosen != current:
        select_world(chosen)
        st.rerun()

    return chosen, payload


def model_select(options: Dict, key: str, default: str = "") -> str:
    """The model picker: one model (all through Runware) renders each image."""
    providers = list(options['providers'])
    current = default if default in providers else options['default_provider']
    return st.selectbox(
        "Model", providers, index=providers.index(current), format_func=options['providers'].get, key=key
    )
