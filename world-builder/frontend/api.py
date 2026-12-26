"""The only module that talks to the backend: ``api.view_world(world="harbour")`` runs that action of its
``app/actions.py``. The frontend never writes to the data folder: it only opens the files whose paths the backend gives.
"""

import os
from pathlib import Path

import requests
import streamlit as st

BACKEND_URL = os.environ.get("BACKEND_URL", "http://localhost:8000").rstrip("/")
#: ``data/`` at the repository root, where a local backend writes, unless ``DATA_DIR`` says otherwise.
DATA_DIR = Path(os.environ.get("DATA_DIR") or Path(__file__).resolve().parents[2] / "data")
HEADERS = {"x-api-key": key} if (key := os.environ.get("MCP_API_KEY", "").strip()) else {}


class ApiError(Exception):
    """An action the backend refused or could not finish. ``str()`` is the reason."""


def __getattr__(action: str):
    if action.startswith("_"):
        raise AttributeError(action)

    def call(**arguments):
        try:
            response = requests.post(f"{BACKEND_URL}/api/{action}", json=arguments, headers=HEADERS, timeout=300)
        except requests.ConnectionError as error:
            raise ApiError(f"The backend is not reachable at {BACKEND_URL}.") from error
        except requests.RequestException as error:  # it arrived, and the answer did not
            raise ApiError("The backend did not answer in time. It may still be working: reload the page before "
                           "trying again.") from error
        if not response.ok:
            is_json = response.headers.get("content-type") == "application/json"
            raise ApiError(response.json()["detail"] if is_json else response.text or response.reason)
        return response.json()
    return call


@st.cache_data(ttl=300, show_spinner=False)
def options() -> dict:
    """What the forms offer."""
    return __getattr__("options")()


def file(media: dict) -> Path:
    """An image or video as this service opens it."""
    return DATA_DIR / media["path"]
