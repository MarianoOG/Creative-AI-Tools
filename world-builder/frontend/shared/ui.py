"""Small UI pieces every page uses: the top bar and its view picker, the body of a view, error display,
the image grid, navigation and plurals."""

from __future__ import annotations

import re
from contextlib import contextmanager
from typing import Dict, Iterator, Sequence, Tuple, TypeVar

import streamlit as st

import api

#: Images per row in every grid.
COLUMNS = 3

T = TypeVar("T")


@contextmanager
def top_bar() -> Iterator[None]:
    """A page's top bar: one row that stays on screen as the page scrolls (styled in ``app.py``).
    It holds the page's views and its main actions, in place of a title."""
    with st.container(key="top_bar"):
        yield


def view_picker(views: Dict[str, str], state_key: str, container=st) -> str:
    """A segmented picker of ``views`` (name -> icon) that remembers the choice in ``state_key`` across
    pages. Clicking the picked view again keeps it (a segmented control would otherwise unselect it)."""
    widget_key = f"{state_key}_pick"
    if st.session_state.get(state_key) not in views:
        st.session_state[state_key] = next(iter(views))
    if st.session_state.get(widget_key) is None:
        st.session_state[widget_key] = st.session_state[state_key]

    def keep() -> None:
        if st.session_state[widget_key] is None:
            st.session_state[widget_key] = st.session_state[state_key]
        else:
            st.session_state[state_key] = st.session_state[widget_key]

    container.segmented_control("View", list(views), format_func=lambda name: f"{views[name]} {name}",
                                key=widget_key, on_change=keep, label_visibility='collapsed')
    return st.session_state[state_key]


@contextmanager
def view_body(state_key: str, view: str) -> Iterator[None]:
    """The content of the picked ``view``, which fades in (styled in ``app.py``) when the view changes, and
    only then. Streamlit keeps the same element across reruns, so a change of view flips its key between
    two names whose animations are the same: a new animation name is what makes the browser play it again."""
    shown, flip = f"{state_key}_shown", f"{state_key}_fade"
    if st.session_state.get(shown) != view:
        st.session_state[shown] = view
        st.session_state[flip] = 'b' if st.session_state.get(flip) == 'a' else 'a'
    slug = re.sub(r'[^A-Za-z0-9]+', '_', f"{state_key}_{view}").strip('_')
    with st.container(key=f"view_{slug}__fade_{st.session_state[flip]}"):
        yield


@contextmanager
def show_errors() -> Iterator[None]:
    """Show a refused or failed API call as an error and skip the rest of the block. Reruns pass through."""
    try:
        yield
    except api.ApiError as exc:
        st.error(str(exc))


def grid(items: Sequence[T], columns: int = COLUMNS) -> Iterator[Tuple[st.delta_generator.DeltaGenerator, T]]:
    """``(column, item)`` pairs that lay ``items`` out in rows of ``columns``."""
    for start in range(0, len(items), columns):
        yield from zip(st.columns(columns), items[start:start + columns])


def plural(count: int, noun: str) -> str:
    return f"{count} {noun}{'s' if count != 1 else ''}"


def open_asset(asset_type: str, name: str) -> None:
    st.session_state.current_asset = (asset_type, name)
    st.switch_page("pages/asset.py")


def open_script(piece: str) -> None:
    st.session_state.current_piece = piece
    st.switch_page("pages/script.py")


def usage_line(used: Dict, unit: str) -> str:
    """``Tagged on 3 shots in The Lost Lantern and Pilot.``, or empty when it is not used anywhere."""
    if not used or not used.get('count'):
        return ""
    return f"Tagged on {plural(used['count'], unit)} in {' and '.join(used['pieces'])}; the tags are removed too."
