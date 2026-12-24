"""The zips of the Storyboard and Video pages: every frame or clip, in story order, and two tables for the edit."""

import csv
import io
import zipfile

import streamlit as st

import api


@st.cache_data(show_spinner=False, max_entries=4)
def _zip(files: dict[str, dict], texts: dict[str, str]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, media in files.items():
            archive.write(api.file(media), name)
        for name, text in texts.items():
            archive.writestr(name, text)
    return buffer.getvalue()


def _table(*rows: list) -> str:
    buffer = io.StringIO()
    csv.writer(buffer).writerows(rows)
    return buffer.getvalue()


def _button(label: str, view: dict, what: str, files: dict, texts: dict, help: str) -> None:
    ready = bool(files or texts)
    st.sidebar.download_button(
        label, _zip(files, texts) if ready else b"", f"{view['world']}_{view['piece']}_{what}.zip", "application/zip",
        icon=":material/download:", width="stretch", disabled=not ready, help=help)


def frames_button(view: dict) -> None:
    files = {}
    for scene in view["scenes"]:
        for number, shot in enumerate(scene["shots"], 1):
            if shot["media"]:
                files[f"{scene['number']:02}_{number:02}_{shot['id']}{api.file(shot['media']).suffix}"] = shot["media"]
    _button("Export all frames", view, "frames", files, {}, "A zip of every frame, named in story order.")


def clips_button(view: dict, build_elsewhere: dict[str, str]) -> None:
    files, timeline, start = {}, [], 0
    elsewhere = [["where", "kind", "what"]]
    for clip in view["clips"]:
        name = f"{clip['number']:02}_{clip['id']}.mp4" if clip["media"] else ""
        if name:
            files[name] = clip["media"]
        timeline.append([clip["number"], clip["title"], start, clip["seconds"], name, clip["video"] == "current",
                         clip["text"]])
        start += clip["seconds"]
        where, check = f"clip {clip['number']}: {clip['title']}", clip["check"] or {}
        elsewhere += [[where, build_elsewhere[item["kind"]], item["what"]] for item in check.get("build_elsewhere", [])]
        elsewhere += [[where, f"missing {item['type']}", f"{item['name']}: {item['description']}"]
                      for item in check.get("missing_assets", [])]
    head = ["clip", "title", "start_s", "length_s", "file", "up_to_date", "text"]
    texts = {"clips.csv": _table(head, *timeline), "assets.csv": _table(*elsewhere)} if view["clips"] else {}
    _button("Export clips", view, "clips", files, texts,
            "A zip of every clip's video, named in order, with clips.csv (each clip's start, length, file and text) "
            "and assets.csv (what the checks said to build elsewhere, and the missing assets).")
