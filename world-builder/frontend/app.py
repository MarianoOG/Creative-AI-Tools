"""World Builder's pages. Run ``streamlit run app.py`` in ``frontend/`` with the backend running."""

from pathlib import Path

import streamlit as st

import api
import ui

st.set_page_config(page_title="World Builder", page_icon=":material/public:", layout="wide")
st.html(Path(__file__).with_name("style.css"))

st.session_state.setdefault("current_world", None)
st.session_state.setdefault("current_piece", None)
st.session_state.setdefault("current_asset", None)  # (type, name, variation, whether it is new): see asset.py
st.session_state.setdefault("drafts", {})  # (world, piece) -> the script as edited and not saved

page = st.navigation({
    "World": [
        st.Page("screens/world.py", title="World", icon=":material/public:", default=True),
        st.Page("screens/asset.py", title="Asset", icon=":material/add_photo_alternate:"),
    ],
    "Story": [
        st.Page("screens/script.py", title="Script", icon=":material/description:"),
        st.Page("screens/storyboard.py", title="Storyboard", icon=":material/movie:"),
        st.Page("screens/video.py", title="Video", icon=":material/videocam:"),
    ],
})
try:
    page.run()
except api.ApiError as error:  # usually the backend being down
    ui.show_notice()
    st.error(str(error))
