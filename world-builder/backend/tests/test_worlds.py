"""Worlds and their assets: what a rename or a delete does to paid work, and files that are damaged."""

import threading
import time

import httpx
import pytest

from app import actions, renders, runware, worlds
from conftest import finish, render, shots

ASSETS = [{"kind": "asset", "asset_type": kind, "id": name}
          for kind, name in (("character", "mara"), ("location", "kitchen"), ("object", "lantern"))]


@pytest.fixture
def held(monkeypatch):
    """Renders wait at Runware until this is called."""
    gate, send = threading.Event(), runware._send
    monkeypatch.setattr(runware, "_send", lambda task: gate.wait(5) and send(task))
    yield gate.set
    gate.set()


def ended(world):
    while renders.rendering(world):
        time.sleep(0.01)
    return [render["error"] for render in renders.last_renders(world)]


def current(world, piece):
    """What is current in a piece: its first clip, then each frame."""
    view = actions.view_piece(world, piece)
    return [view["clips"][0]["video"], *(shot["frame"] for scene in view["scenes"] for shot in scene["shots"])]


@pytest.mark.parametrize("change", [
    lambda world: actions.edit_asset(world, "character", "mara", new_name="Lena"),
    lambda world: actions.remove(world, kind="character", name="mara"),
    lambda world: actions.remove(world, kind="character", name="mara", variation="older")])
def test_an_asset_keeps_its_name_while_something_renders(world, held, change):
    """The render looks for the asset it started with: without it, the image is paid for and lost."""
    actions.generate(world, [actions.Target(**ASSETS[0], variation="older", change="She is sixty.")])
    with pytest.raises(ValueError, match="rendering"):
        change(world)
    actions.edit_asset(world, "character", "mara", "A tall girl.", new_name="mara")  # no rename: nothing to refuse
    held()
    assert ended(world) == [None]
    assert actions.view_world(world)["assets"][0]["media"]


def test_a_rename_waits_for_the_frames_drawn_from_the_asset(world, piece, held):
    actions.check_piece(world, piece)
    actions.generate(world, [actions.Target(kind="frame", id=shots(world, piece)[0]["id"])], piece)
    with pytest.raises(ValueError, match="rendering"):
        actions.edit_asset(world, "character", "mara", new_name="Lena")
    held()
    ended(world)
    assert shots(world, piece)[0]["frame"] == "current"


def test_a_rename_or_a_delete_makes_nothing_out_of_date(world, piece):
    """A clip remembers the names and files of its references: they changed, and the design did not."""
    render(world, *ASSETS)
    finish(world, piece)
    everything = ["current"] * 3
    assert current(world, piece) == everything
    actions.edit_asset(world, "character", "mara", new_name="Lena")
    assert current(world, piece) == everything
    renamed = actions.edit_world(world, new_name=f"{world} two")
    assert current(renamed, piece) == everything
    assert actions.view_piece(renamed, piece)["clips"][0]["check"]
    actions.remove(renamed, kind="object", name="lantern")
    assert current(renamed, piece) == everything


def test_scripts_follow_an_asset_however_its_name_was_typed(world, piece):
    """An assistant sends the name as people write it."""
    actions.check_piece(world, piece)
    actions.edit_asset(world, "character", "Mara", new_name="Lena")
    assert shots(world, piece)[0]["characters"] == ["lena"]
    actions.remove(world, kind="character", name="Lena")
    assert shots(world, piece)[0]["characters"] == []


def test_a_refused_rename_of_a_world_changes_nothing(world):
    taken = actions.create_world(f"{world} b")
    with pytest.raises(ValueError, match="already exists"):
        actions.edit_world(world, style="Oil paint.", new_name=taken)
    assert worlds.read_world(world)["style"] == "Flat ink."


def test_an_image_is_kept_when_its_cost_cannot_be_written(world, monkeypatch):
    def full(*args, **kwargs):
        raise OSError("No space left on device")
    monkeypatch.setattr(runware, "log_cost", full)
    assert render(world, ASSETS[0])[0]["error"] is None
    assert actions.view_world(world)["assets"][0]["media"]


def test_a_paid_clip_that_cannot_be_downloaded_is_still_in_the_costs(world, piece, monkeypatch):
    def dropped(*args, **kwargs):
        raise httpx.ConnectError("dropped")
    actions.check_piece(world, piece)
    monkeypatch.setattr(runware.httpx, "get", dropped)
    monkeypatch.setattr(runware.time, "sleep", lambda seconds: None)
    assert "could not be downloaded" in render(world, {"kind": "clip", "id": "piece"}, piece=piece)[0]["error"]
    assert [cost["usd"] for cost in actions.read_costs(world)] == [0.8]


def test_an_interrupted_line_of_the_cost_log_hides_only_itself(world, piece):
    render(world, ASSETS[0])
    with (worlds.world_folder(world) / "cost_log.jsonl").open("a") as log:
        log.write('{"at": "2026-01-')
    assert actions.view_world(world)["spent_usd"] == 0.05
    render(world, ASSETS[1])
    assert actions.view_piece(world, piece) and actions.view_world(world)["spent_usd"] == 0.1


def test_a_folder_without_a_script_hides_only_itself(world, piece):
    (worlds.world_folder(world) / "pieces" / "copying").mkdir()
    assert world in [found["name"] for found in actions.list_worlds()]
    assert [found["name"] for found in actions.view_world(world)["pieces"]] == [piece]
    actions.edit_asset(world, "character", "mara", new_name="Lena")
