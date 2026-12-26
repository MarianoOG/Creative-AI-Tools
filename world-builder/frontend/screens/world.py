"""World: its characters, locations and objects, with every variation of each, and its pieces."""

import base64
import html
from io import BytesIO
from urllib.parse import urlencode

import streamlit as st
from PIL import Image

import api
import ui

VIEWS = {"Characters": ":material/person:", "Locations": ":material/landscape:", "Objects": ":material/category:",
         "Pieces": ":material/movie:"}


@st.cache_data(show_spinner=False, max_entries=256)
def thumbnail(path: str) -> str:
    """A small image as a data URI, for a tile that is a link."""
    image = Image.open(api.DATA_DIR / path).convert("RGB")
    image.thumbnail((960, 540))
    buffer = BytesIO()
    image.save(buffer, "JPEG", quality=85)
    return "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode()


def edit_button(key: str, page: str, state: str, value) -> None:
    if st.button("Edit", key=f"edit_{key}", width="stretch"):
        st.session_state[state] = value
        st.switch_page(page)


def asset_tile(asset: dict, variation: dict) -> None:
    kind, name, label = asset["type"], asset["name"], variation["name"]
    if variation["media"]:
        link = "asset?" + urlencode({"world": world, "type": kind, "name": name, "variation": label})
        st.html(f'<a href="{link}" target="_self">'
                f'<img class="tile" src="{thumbnail(variation["media"]["path"])}" alt="{name} {label}"></a>')
    else:
        st.info("No image yet.")
    several = len(asset["variations"]) > 1
    star = " :material/star:" * (several and label == asset["preferred"])
    st.markdown(f"**{name}**" + f" · {label}" * several + star)
    edit, delete = st.columns([3, 1])
    with edit:
        edit_button(f"{kind}_{name}_{label}", "screens/asset.py", "current_asset", (kind, name, label, False))
    with delete:
        ui.delete_variation(world, asset, variation)


def piece_card(piece: dict) -> None:
    name, video = piece["name"], piece["type"] == "video"
    with st.container(border=True):
        st.markdown(f"**{ui.md(piece['title'])}** " + (":blue-badge[Video]" if video else ":violet-badge[Still]"))
        counts = [ui.plural(piece[f"{unit}_count"], unit) for unit in ("scene", "shot", "clip")[:3 if video else 2]]
        st.caption(" · ".join([f"`{name}`", *counts]))
        st.html(f'<div class="synopsis">{html.escape(piece["synopsis"])}</div>')
        edit, delete = st.columns([3, 1])
        with edit:
            edit_button(f"piece_{name}", "screens/script.py", "current_piece", name)
        with delete:
            ui.delete_button(f"Removes **{name}** from the app. Its folder, with every frame and clip, is kept, hidden, "
                             "in the data folder.", "Delete piece", f"piece_{name}",
                             lambda: ui.act("Deleted.", "remove", world=world, piece=name))


def new_piece() -> None:
    with st.popover("New piece", icon=":material/add:", type="primary", width="stretch"):
        title = st.text_input("Title", key="new_title",
                              help="Also names the piece's folder. Spaces and punctuation become underscores.")
        synopsis = st.text_area("Synopsis", key="new_synopsis", height=120)
        kind = st.segmented_control("Type", ["video", "still"], default="video", format_func=str.capitalize,
                                    help="Video: clips of up to 30 seconds, one per section of the script. Still: one "
                                         "picture per shot (an illustrated book, slides).")
        ratio = st.selectbox("Aspect ratio", list(api.options()["aspect_ratios"]),
                             help="Every frame and clip of the piece uses this aspect ratio.")
        if st.button("Create", disabled=not (title.strip() and kind), key="new_piece"):
            if created := ui.act("", "create_piece", world=world, title=title, synopsis=synopsis, aspect_ratio=ratio,
                                 type=kind):
                st.session_state.current_piece = created
                st.switch_page("screens/script.py")
            ui.show_notice()


world = ui.pick_world()
data = api.view_world(world=world)
with ui.top_bar():
    picker, spent, new = st.columns([5, 3, 2], vertical_alignment="center")
    with picker:
        view = ui.view_picker(VIEWS, "world_view")
    estimated = any(entry["estimated"] for entry in api.read_costs(world=world))
    spent.caption(f"Spent on renders: **{ui.money(data['spent_usd'])}**{' (some estimated)' * estimated}",
                  help="Estimated: a render the provider reported no cost for is logged at its list price.")
    with new:
        if view == "Pieces":
            new_piece()
        else:
            kind = ui.TAGS[view.lower()]
            if st.button(f"New {kind}", icon=":material/add:", type="primary", width="stretch"):
                st.session_state.current_asset = (kind, "", "", True)
                st.switch_page("screens/asset.py")
ui.show_notice()
ui.render_panel(data)
items = data["pieces"] if view == "Pieces" else [(asset, variation) for asset in data["assets"] if asset["type"] ==
                                                 ui.TAGS[view.lower()] for variation in asset["variations"]]
if not items:
    st.info(f"No {view.lower()} in {world} yet.")
for item in ui.grid(items):
    if view == "Pieces":
        piece_card(item)
    else:
        asset_tile(*item)
