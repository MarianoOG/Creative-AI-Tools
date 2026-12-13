"""World: the current world's characters, locations and objects (each by its preferred image), and its pieces (videos and stills).

The top bar (which stays on screen as the page scrolls) picks one of the four
views, says what the world has cost so far, and has the view's New button.
"""

from __future__ import annotations

import base64
import html
from io import BytesIO
from urllib.parse import urlencode

import streamlit as st
from PIL import Image

import api
from shared.state import notify, show_notice
from shared.story import render_activity
from shared.ui import grid, open_asset, open_script, plural, show_errors, top_bar, usage_line, view_body, view_picker
from shared.worlds import render_world_switcher

ASSET_TABS = {'character': "Characters", 'location': "Locations", 'object': "Objects"}
#: The views, with their icons, in the order the bar shows them.
VIEWS = {"Characters": ":material/person:", "Locations": ":material/landscape:", "Objects": ":material/category:",
         "Pieces": ":material/movie:"}
THUMBNAIL = (960, 540)


@st.cache_data(show_spinner=False, max_entries=256)
def thumbnail(path: str, mtime: float) -> str:
    """A small JPEG of an image as a data URI, for the clickable tile. ``mtime`` is only a cache key."""
    image = Image.open(api.file_path(path)).convert("RGB")
    image.thumbnail(THUMBNAIL)
    buffer = BytesIO()
    image.save(buffer, "JPEG", quality=85)
    return "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode()


def stay_on(tab: str) -> None:
    """Keep showing ``tab`` (a view's name) after the next rerun."""
    st.session_state.world_tab = tab


def render_actions(key: str, edit, confirm_text: str, delete_label: str, delete) -> None:
    """One row: Edit (wide) and a trash button that opens a popover to confirm the delete."""
    edit_col, delete_col = st.columns([3, 1])
    if edit_col.button("Edit", key=f"edit_{key}", width='stretch'):
        edit()
    with delete_col.popover(":material/delete:", width='stretch', help="Delete"):
        st.warning(confirm_text)
        if st.button(delete_label, icon=":material/delete:", key=f"delete_{key}"):
            delete()


def render_tile(world: str, asset: dict) -> None:
    """The preferred image (a link to the Asset page), the name with its variation count, Edit and Delete."""
    asset_type, name = asset['asset_type'], asset['name']
    preferred = next((v for v in asset['variations'] if v['name'] == asset['preferred']), None)
    if preferred:
        link = "asset?" + urlencode({'world': world, 'type': asset_type, 'name': name})
        st.markdown(
            f'<a href="{link}" target="_self"><img src="{thumbnail(preferred["path"], preferred["mtime"])}" '
            f'alt="{name}" style="width:100%;border-radius:0.5rem;display:block"></a>',
            unsafe_allow_html=True,
        )
    else:
        st.info("No images yet.")
    st.markdown(f"**{name}** &nbsp;:gray[{plural(len(asset['variations']), 'variation')}]")

    def delete() -> None:
        stay_on(ASSET_TABS[asset_type])
        api.delete("/assets", world=world, asset_type=asset_type, name=name)
        notify('success', f"Removed **{name}** from {world}.")

    render_actions(
        f"{asset_type}_{name}", lambda: open_asset(asset_type, name),
        " ".join(part for part in (
            f"Removes **{name}** from the world.",
            usage_line(asset.get('used_in'), "scene" if asset_type == "location" else "shot"),
            "Its image files stay in the data folder.") if part),
        f"Delete {asset_type}", delete,
    )


def render_new_asset(world: str, asset_type: str) -> None:
    """Create an asset (name and description only) and open it on the Asset page to generate its images."""
    with st.popover(f"New {asset_type}", icon=":material/add:", type="primary", width='stretch'):
        name = st.text_input("Name", placeholder=f"{asset_type}_name", key=f"new_name_{asset_type}",
                             help="Used in scripts. Spaces and punctuation become underscores.")
        description = st.text_area("Description", key=f"new_description_{asset_type}", height=120)
        if st.button("Create", disabled=not (name.strip() and description.strip()), key=f"new_go_{asset_type}"):
            stay_on(ASSET_TABS[asset_type])
            with show_errors():
                created = api.post("/assets", json={
                    'world': world, 'asset_type': asset_type, 'name': name, 'description': description,
                })['asset']
                open_asset(asset_type, created['name'])


def render_assets(world: str, asset_type: str) -> None:
    assets = api.get("/assets", world=world, asset_type=asset_type)['assets']
    if not assets:
        st.info(f"No {asset_type}s in {world} yet.")
        return
    for column, asset in grid(assets):
        with column:
            render_tile(world, asset)


def render_new_piece(world: str) -> None:
    """Create a piece (title, synopsis, type and aspect ratio) and open it on the Script page to write it."""
    with st.popover("New piece", icon=":material/add:", type="primary", width='stretch'):
        title = st.text_input("Title", key="new_piece_title",
                              help="Also names the piece's folder. Spaces and punctuation become underscores.")
        synopsis = st.text_area("Synopsis", key="new_piece_synopsis", height=120)
        options = api.options()
        types = list(options['piece_types'])
        piece_type = st.segmented_control(
            "Type", types, default=types[0], format_func=options['piece_types'].get, key="new_piece_type",
            help="Video: clips of up to 30 seconds, one per section of the script. Still: one picture per shot "
                 "(an illustrated book, slides).")
        aspect_ratio = st.selectbox("Aspect ratio", options['aspect_ratios'], key="new_piece_ratio",
                                    help="Every frame and clip of the piece uses this aspect ratio.")
        if st.button("Create", disabled=not title.strip() or not piece_type, key="new_piece_go"):
            stay_on("Pieces")
            with show_errors():
                created = api.post(f"/worlds/{world}/pieces", json={
                    'title': title, 'synopsis': synopsis, 'aspect_ratio': aspect_ratio, 'type': piece_type,
                })['name']
                open_script(created)


def render_piece(world: str, piece: dict) -> None:
    """A compact card: title, type, counts, the synopsis cut to three lines, Edit and Delete."""
    name = piece['name']
    with st.container(border=True):
        badge = ":blue-badge[Video]" if piece['type'] == "video" else ":violet-badge[Still]"
        st.markdown(f"**{piece['title']}** {badge}")
        counts = [plural(piece['scene_count'], 'scene'), plural(piece['shot_count'], 'shot')]
        if piece['type'] == "video":
            counts.append(plural(piece['clip_count'], 'clip'))
        st.caption(f"`{name}` · " + " · ".join(counts))
        st.markdown(f'<div class="synopsis">{html.escape(piece["synopsis"] or "")}</div>', unsafe_allow_html=True)

        def delete() -> None:
            stay_on("Pieces")
            api.delete(f"/worlds/{world}/pieces/{name}")
            notify('success', f"Deleted piece **{name}**.")

        render_actions(
            f"piece_{name}", lambda: open_script(name),
            f"Removes **{name}** from the app. Its folder, with every frame and clip, is kept, hidden, in the "
            "data folder.", "Delete piece", delete,
        )


def render_pieces(world: str) -> None:
    """Every piece, newest first, three to a row."""
    pieces = api.get(f"/worlds/{world}/pieces")['pieces']
    if not pieces:
        st.info(f"No pieces in {world} yet.")
    for column, piece in grid(pieces):
        with column:
            render_piece(world, piece)


def cost_summary(world: str) -> str:
    costs = api.get(f"/worlds/{world}/costs")
    if not costs['entries']:
        return "Nothing spent on renders yet."
    note = " (some estimated)" if any(e['estimated'] for e in costs['entries']) else ""
    return f"Spent on renders: **\\${costs['total']:.2f}**{note}"


def main() -> None:
    world, _ = render_world_switcher()
    with top_bar():
        view_col, cost_col, new_col = st.columns([5, 3, 1.6], vertical_alignment='center')
        view = view_picker(VIEWS, 'world_tab', view_col)
        cost_col.caption(cost_summary(world),
                         help="Estimated: renders made before everything went through Runware, or that Runware "
                              "reported no cost for, are logged at list price.")
        with new_col:
            if view == "Pieces":
                render_new_piece(world)
            else:
                render_new_asset(world, next(key for key, name in ASSET_TABS.items() if name == view))
    show_notice()
    render_activity(world)

    with view_body('world_tab', view):
        if view == "Pieces":
            render_pieces(world)
        else:
            render_assets(world, next(key for key, name in ASSET_TABS.items() if name == view))


main()
