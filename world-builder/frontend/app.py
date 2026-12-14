"""World Builder UI. Run ``streamlit run app.py`` from ``frontend/`` with the backend running."""

from __future__ import annotations

import streamlit as st

import api
from shared.state import init_session_state

st.set_page_config(page_title="World Builder", page_icon=":material/public:", layout="wide")
init_session_state()

# What .streamlit/config.toml cannot set (the project's design system). Blue marks
# what is chosen (the current page, the selected tab, the picked view); amber marks
# the page's one main action (Streamlit's primary button, one per page: New, Generate,
# Save, or on the Video page the next clip's Check or Generate).
# Streamlit always draws primary-button text in white, so the amber `accent` fill
# with its dark `on-accent` label is set here.
# Motion is the design system's Settle (duration-move 240ms, ease-settle): buttons give
# when pressed, the current page lands and settles, and a new view fades in
# (shared.ui.view_body). The view picker and pills switch instantly: Streamlit redraws
# them on every rerun, so a motion on them would replay for no reason.
st.html(
    """
    <style>
    [data-testid="stBaseButton-primary"]:not(:disabled),
    [data-testid="stBaseButton-primaryFormSubmit"]:not(:disabled),
    [data-testid="stPopoverButton"][kind="primary"]:not(:disabled) {
        background-color: #f59e0b;   /* accent (amber-500) */
        border-color: #f59e0b;
        color: #0e0e10;              /* on-accent (grey-950) */
    }
    [data-testid="stPopoverButton"][kind="primary"]:not(:disabled) * {
        color: #0e0e10;
    }
    [data-testid="stBaseButton-primary"]:not(:disabled):hover,
    [data-testid="stBaseButton-primaryFormSubmit"]:not(:disabled):hover,
    [data-testid="stBaseButton-primary"]:not(:disabled):active,
    [data-testid="stBaseButton-primaryFormSubmit"]:not(:disabled):active,
    [data-testid="stPopoverButton"][kind="primary"]:not(:disabled):hover {
        background-color: #f59e0b;
        border-color: #f59e0b;
        color: #0e0e10;
        /* catch-accent: amber below, a touch of the key from the top-left */
        box-shadow: 0 10px 28px -12px rgba(245, 158, 11, 0.7),
                    -10px -10px 28px -14px rgba(0, 149, 255, 0.45);
    }
    [data-testid="stBaseButton-primary"]:focus-visible,
    [data-testid="stBaseButton-primaryFormSubmit"]:focus-visible,
    [data-testid="stPopoverButton"][kind="primary"]:focus-visible {
        outline: 2px solid #61b0fe;  /* ring (blue-400), 2px out, like every button */
        outline-offset: 2px;
        box-shadow: none;
    }
    /* Settle: every button gives to 97% while pressed and springs back on release */
    [data-testid="stBaseButton-primary"],
    [data-testid="stBaseButton-primaryFormSubmit"],
    [data-testid="stBaseButton-secondary"],
    [data-testid="stBaseButton-secondaryFormSubmit"],
    [data-testid="stBaseButton-tertiary"],
    [data-testid="stPopoverButton"] {
        transition: background-color 200ms cubic-bezier(0.16, 1, 0.3, 1),
                    border-color 200ms cubic-bezier(0.16, 1, 0.3, 1),
                    color 200ms cubic-bezier(0.16, 1, 0.3, 1),
                    box-shadow 200ms cubic-bezier(0.16, 1, 0.3, 1),
                    transform 240ms cubic-bezier(0.34, 1.3, 0.64, 1);   /* duration-move, ease-settle */
    }
    [data-testid="stBaseButton-primary"]:active:not(:disabled),
    [data-testid="stBaseButton-primaryFormSubmit"]:active:not(:disabled),
    [data-testid="stBaseButton-secondary"]:active:not(:disabled),
    [data-testid="stBaseButton-secondaryFormSubmit"]:active:not(:disabled),
    [data-testid="stBaseButton-tertiary"]:active:not(:disabled),
    [data-testid="stPopoverButton"]:active:not(:disabled) {
        transform: scale(0.97);
        transition-duration: 80ms;
    }
    /* Fade: a view's content (shared.ui.view_body) fades up 4px when the view changes */
    [class*="__fade_a"] { animation: og-fade-a 240ms cubic-bezier(0.16, 1, 0.3, 1) both; }
    [class*="__fade_b"] { animation: og-fade-b 240ms cubic-bezier(0.16, 1, 0.3, 1) both; }
    @keyframes og-fade-a { from { opacity: 0; transform: translateY(4px); } }
    @keyframes og-fade-b { from { opacity: 0; transform: translateY(4px); } }
    /* The selected tab takes the key: on-selected label and a key underline */
    button[role="tab"][aria-selected="true"],
    button[role="tab"][aria-selected="true"] p {
        color: #61b0fe;              /* on-selected (blue-400) */
    }
    [data-baseweb="tab-highlight"] {
        background-color: #0095ff;   /* key (blue-500) */
    }
    /* A view picker is the design system's SegmentedControl: a dark well with a border-strong
       edge at radius-sm (8px), its segments apart inside it at 5px, instead of Streamlit's joined bar */
    [data-baseweb="button-group"][role="radiogroup"] {
        display: inline-flex;
        gap: 3px;
        padding: 3px;
        width: auto;
        background-color: #0e0e10;   /* background (grey-950) */
        border: 1px solid #67676f;   /* border-strong (grey-600) */
        border-radius: 8px;          /* radius-sm */
    }
    [data-baseweb="button-group"][role="radiogroup"] > button {
        margin: 0;
        min-height: 34px;
        border-radius: 5px;
    }
    [data-baseweb="button-group"][role="radiogroup"] > button:not([kind$="Active"]) {
        background-color: transparent;
        border-color: transparent;
    }
    /* The picked option of a view picker (and pills) is chosen: selected ground, blue label and edge */
    [data-testid="stBaseButton-segmented_controlActive"],
    [data-testid="stBaseButton-pillsActive"] {
        background-color: rgba(0, 149, 255, 0.14);   /* selected */
        border-color: rgba(97, 176, 254, 0.55);       /* selected-border */
        color: #61b0fe;                                /* on-selected */
    }
    [data-testid="stBaseButton-segmented_controlActive"] p,
    [data-testid="stBaseButton-pillsActive"] p {
        color: #61b0fe;
    }
    /* A page's view picker (shared.ui.view_picker, in the top bar) is the design system's tabs
       instead: no well and no box, the labels apart on the ground, foreground-muted until hovered;
       the chosen one is on-selected at 600 over a 2px key underline. Other pickers keep the well. */
    .st-key-top_bar [data-baseweb="button-group"][role="radiogroup"] {
        gap: 24px;                   /* space-6 */
        padding: 0;
        background-color: transparent;
        border: 0;
        border-radius: 0;
    }
    .st-key-top_bar [data-baseweb="button-group"][role="radiogroup"] > button,
    .st-key-top_bar [data-baseweb="button-group"][role="radiogroup"] > button:hover {
        min-height: 36px;
        padding: 0;
        background-color: transparent;
        border: 0;
        border-radius: 0;
        box-shadow: none;
    }
    .st-key-top_bar [data-baseweb="button-group"][role="radiogroup"] > button,
    .st-key-top_bar [data-baseweb="button-group"][role="radiogroup"] > button * {
        color: #8e8e96;              /* foreground-muted (grey-500) */
    }
    .st-key-top_bar [data-baseweb="button-group"][role="radiogroup"] > button:hover,
    .st-key-top_bar [data-baseweb="button-group"][role="radiogroup"] > button:hover * {
        color: #ededee;              /* foreground (grey-100) */
    }
    .st-key-top_bar [data-baseweb="button-group"][role="radiogroup"] > button[data-testid="stBaseButton-segmented_controlActive"],
    .st-key-top_bar [data-baseweb="button-group"][role="radiogroup"] > button[data-testid="stBaseButton-segmented_controlActive"]:hover {
        box-shadow: inset 0 -2px 0 #0095ff;   /* the key underline */
    }
    .st-key-top_bar [data-baseweb="button-group"][role="radiogroup"] > button[data-testid="stBaseButton-segmented_controlActive"],
    .st-key-top_bar [data-baseweb="button-group"][role="radiogroup"] > button[data-testid="stBaseButton-segmented_controlActive"] * {
        color: #61b0fe;              /* on-selected (blue-400) */
        font-weight: 600;
    }
    .st-key-top_bar [data-baseweb="button-group"][role="radiogroup"] > button:focus-visible {
        outline: 2px solid #61b0fe;  /* ring */
        outline-offset: 2px;
    }
    /* A picked tag (multiselect) keeps Streamlit's key fill; white on it is 3.1:1, so its
       label and remove icon take the dark on-accent (grey-950), 6.2:1 */
    [data-baseweb="tag"] span,
    [data-baseweb="tag"] svg {
        color: #0e0e10;
    }
    /* The current page in the sidebar navigation, chosen the same way */
    [data-testid="stSidebarNavLink"][aria-current="page"] {
        background-color: rgba(0, 149, 255, 0.14);
        box-shadow: inset 0 0 0 1px rgba(97, 176, 254, 0.55);
        animation: og-settle-row 240ms cubic-bezier(0.34, 1.3, 0.64, 1);   /* Settle: lands from 97% */
    }
    @keyframes og-settle-row { from { transform: scale(0.97); } }
    [data-testid="stSidebarNavLink"][aria-current="page"] span {
        color: #61b0fe;
    }
    /* A piece card's synopsis: at most three lines, and always three lines tall so cards line up */
    .synopsis {
        display: -webkit-box;
        -webkit-line-clamp: 3;
        -webkit-box-orient: vertical;
        overflow: hidden;
        min-height: 4.5em;
        line-height: 1.5;
        margin-bottom: 0.5rem;
    }
    /* Pages start with their top bar instead of a title, so less space above it */
    .stMainBlockContainer {
        padding-top: 3.5rem;
    }
    /* A page's top bar (shared.ui.top_bar) stays on screen, under Streamlit's header, as the page
       scrolls. Its wrapper is what sticks: the bar alone is exactly as tall as the wrapper and
       would have no room to move. A band above it hides what scrolls between it and the window's top. */
    [data-testid="stLayoutWrapper"]:has(> .st-key-top_bar) {
        position: sticky;
        top: 3.75rem;
        z-index: 99;
    }
    [data-testid="stLayoutWrapper"]:has(> .st-key-top_bar)::before {
        content: "";
        position: absolute;
        left: 0;
        right: 0;
        bottom: 100%;
        height: 4rem;
        background-color: #0e0e10;  /* background (grey-950) */
    }
    .st-key-top_bar {
        background-color: #0e0e10;
        padding: 0.5rem 0;
        border-bottom: 1px solid #2c2c30;  /* border (grey-700) */
    }
    /* New world and the settings gear above the world picker: the label on one line, both buttons as tall */
    .st-key-world_actions button {
        height: 2.5rem;
        white-space: nowrap;
    }
    .st-key-world_actions button p {
        white-space: nowrap;
    }
    @media (prefers-reduced-motion: reduce) {
        [class*="st-key-view_"], [data-testid="stSidebarNavLink"] { animation: none !important; }
        [data-testid^="stBaseButton"], [data-testid="stPopoverButton"] { transition: none !important; transform: none !important; }
    }
    </style>
    """
)

pages = {
    "World": [
        st.Page("pages/world.py", title="World", icon=":material/public:", default=True),
        st.Page("pages/asset.py", title="Asset", icon=":material/add_photo_alternate:"),
    ],
    "Story": [
        st.Page("pages/script.py", title="Script", icon=":material/description:"),
        st.Page("pages/storyboard.py", title="Storyboard", icon=":material/movie:"),
        st.Page("pages/video.py", title="Video", icon=":material/videocam:"),
    ],
}

try:
    st.navigation(pages).run()
except api.ApiError as exc:
    # Anything a page did not handle itself, usually the backend being down.
    st.error(str(exc))
