"""The backend from outside: the actions over HTTP, the MCP tools and their app, files and the key."""

import base64
import json

import pytest
from conftest import SCRIPT, jpeg, render, shots, vary
from fastapi.testclient import TestClient
from mcp.server.mcpserver.exceptions import ToolError

from app import actions, main, media, runware, tools

client = TestClient(main.app, base_url="http://localhost:8000")
KEY = "k" * 32


@pytest.fixture(scope="module")
def use():
    """Call a tool over HTTP. The MCP server starts once per process, so every test shares this one."""
    with TestClient(main.app, base_url="http://localhost:8000") as session:
        def call(tool: str, /, **arguments) -> dict:
            answer = session.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                                "params": {"name": tool, "arguments": arguments}},
                                  headers={"Accept": "application/json, text/event-stream"}).json()["result"]
            if answer.get("isError"):
                raise ToolError(answer["content"][0]["text"])
            return answer
        yield call


def said(answer: dict) -> dict:
    """What the assistant reads."""
    return json.loads(answer["content"][0]["text"])


def test_actions_over_http(world):
    view = client.post("/api/view_world", json={"world": world})
    assert view.status_code == 200 and view.json()["assets"][0]["name"] == "mara"
    assert client.post("/api/options").json()["video"]["max_seconds"] == 30
    for name, arguments, code, words in (
        ("view_world", {"world": "../x"}, 400, "no world"), ("view_world", {}, 400, "world"),
        ("generate", {"world": world, "targets": [{"kind": "x", "id": "a"}]}, 400, "kind"), ("nothing", {}, 404, "no")):
        answer = client.post(f"/api/{name}", json=arguments)
        assert answer.status_code == code and words in answer.json()["detail"]


def test_a_conversation_from_a_world_to_a_clip(use):
    use("save_world", world="Harbour", create=True, style="Ink.", context="A sailor comes home.")
    saved = said(use("save_assets", world="harbour", assets=[
        {"type": "character", "name": "Mara", "description": "A sailor."}, {"type": "object", "name": "Lantern"}]))
    assert saved["saved"] == ["Mara"] and "description" in saved["failed"][0]
    started = use("generate", world="harbour", budget_usd=1,
                  targets=[{"kind": "asset", "id": "mara", "asset_type": "character"}])
    assert said(started)["started"] == ["mara (original)"]
    assert said(use("wait_for_renders", world="harbour"))["last_renders"][0]["error"] is None

    piece = said(use("save_script", world="harbour", title="Pilot", text=SCRIPT))["piece"]
    results = said(use("check_piece", world="harbour", piece=piece))["results"]
    assert results[0]["check"]["text_leaves_out"] == ["Camera"]
    view = use("view_piece", world="harbour", piece=piece)
    first = view["structuredContent"]["scenes"][0]["shots"][0]["id"]
    assert '"media"' not in view["content"][0]["text"]
    edited = said(use("edit_piece", world="harbour", piece=piece, clips=[{"id": "piece", "seconds": 6}]))
    assert edited["clips"][0]["seconds"] == 6
    use("generate", world="harbour", piece=piece, budget_usd=5,
        targets=[{"kind": "frame", "id": first}, {"kind": "clip", "id": "piece"}])
    assert said(use("wait_for_renders", world="harbour"))["spent_usd"] == pytest.approx(0.58)
    seen = use("look", world="harbour", piece=piece, targets=[
        {"kind": "asset", "id": "mara", "asset_type": "character"}, {"kind": "frame", "id": first},
        {"kind": "reference", "id": "mara", "asset_type": "character"}])["content"]
    assert [part["type"] for part in seen] == ["text", "image", "text", "image", "text"]

    shorter = SCRIPT.replace("Mara walks in, wide shot. Still camera.\n\nMARA\nHello?\n\n", "")
    refused = said(use("save_script", world="harbour", piece=piece, text=shorter))
    assert not refused["saved"] and refused["changes"]["frames_removed"] == 1
    assert said(use("save_script", world="harbour", piece=piece, text=shorter, confirm_removals=True))["saved"]
    version = use("view_piece", world="harbour", piece=piece)["structuredContent"]["versions"][0]["name"]
    use("save_script", world="harbour", piece=piece, restore_version=version)
    assert shots("harbour", piece)[0]["frame"] == "current"

    with pytest.raises(ToolError, match="Say which"):
        use("remove", world="harbour", what="asset", name="mara")
    use("remove", world="harbour", what="asset", name="mara", asset_type="character")
    use("remove", world="harbour", what="world")
    with pytest.raises(ToolError, match="no world"):
        use("view_world", world="harbour")
    assert "styles" in said(use("view_world"))


@pytest.mark.parametrize("page", [(), ("cards/shell.html", "asset.js")])
def test_the_app_and_the_cards_are_one_page_that_loads_nothing(page):
    html = tools._app_html(*page)
    assert "globalThis.App=" in html and "<script src" not in html
    assert "/*EXT_APPS*/" not in html and "/*CARD*/" not in html


def test_the_asset_card_shows_one_image_and_only_names_the_rest(world, use):
    empty = use("show_asset", world=world, name="mara")["structuredContent"]
    assert empty["asset"]["media"] is None and empty["asset"]["variation"] == "original"
    assert [asset["name"] for asset in empty["assets"]] == ["mara", "kitchen", "lantern"]
    mara = {"kind": "asset", "id": "mara", "asset_type": "character"}
    render(world, mara, image_model="flux-3")
    render(world, vary(world))
    card = use("show_asset", world=world, name="Mara")["structuredContent"]
    assert (card["asset"]["variation"], card["asset"]["variations"]) == ("original", ["original", "older"])
    assert card["image_model"] == "flux-3" and card["rendering"] is card["error"] is None  # redrawn by the same model
    assert json.dumps(card).count('"path"') == 1
    older = use("show_asset", world=world, name="mara", variation="older")["structuredContent"]
    assert older["asset"]["description"] == "A woman, grey hair." and older["asset"]["media"] != card["asset"]["media"]
    for wrong, words in (({"name": "nobody"}, "called"), ({"name": "mara", "asset_type": "object"}, "called"),
                         ({"name": "mara", "variation": "x"}, "no variation")):
        with pytest.raises(ToolError, match=words):
            use("show_asset", world=world, **wrong)


def test_the_assistant_saves_a_variation_like_an_asset(world, use):
    older = {"type": "character", "name": "Mara", "variation": "Older"}
    assert "description" in said(use("save_assets", world=world, assets=[older]))["failed"][0]
    saved = said(use("save_assets", world=world, assets=[older | {"description": "A woman."}]))
    assert not saved["failed"] and "mara (older)" in " ".join(saved["next_steps"])
    use("save_assets", world=world, assets=[older | {"description": "An old woman."}])
    variations = use("view_world", world=world)["structuredContent"]["assets"][0]["variations"]
    assert [(item["name"], item["based_on"], item["description"]) for item in variations] == [
        ("original", None, "A girl."), ("older", "original", "An old woman.")]
    assert said(use("check_character", world=world, name="mara", variation="older"))["text_leaves_out"] == []


def test_the_asset_card_says_why_a_render_failed(world, use, monkeypatch):
    def fail(task):
        raise RuntimeError("no credit")
    monkeypatch.setattr(runware, "_send", fail)
    render(world, {"kind": "asset", "id": "mara", "asset_type": "character"})
    assert use("show_asset", world=world, name="mara")["structuredContent"]["error"] == "no credit"
    assert use("show_asset", world=world, name="lantern")["structuredContent"]["error"] is None


def test_the_app_adds_references_and_loads_files(world, use):
    view = use("edit_references", world=world, asset_type="character", name="mara",
               add=base64.b64encode(jpeg()).decode())["structuredContent"]
    reference = view["assets"][0]["variations"][0]["references"][0]
    assert use("get_media", path=reference["media"]["path"])["structuredContent"]["next"] is None
    view = use("edit_references", world=world, asset_type="character", name="mara", remove=reference["name"])
    assert view["structuredContent"]["assets"][0]["variations"][0]["references"] == []
    with pytest.raises(ToolError, match="no image or video"):
        use("get_media", path=f"assets/{world}/world.json")


def test_files_come_in_parts(tmp_path, monkeypatch):
    monkeypatch.setattr(media, "MAX_BYTES", 10)
    file = tmp_path / "clip.mp4"
    file.write_bytes(bytes(range(25)))
    data, offset = b"", 0
    while offset is not None:
        part = media.part_of(file, offset)
        data, offset = data + base64.b64decode(part["data"]), part["next"]
    assert data == file.read_bytes()


def test_with_a_key_nothing_opens_without_it(world, monkeypatch):
    monkeypatch.setattr(media, "API_KEY", KEY)
    monkeypatch.setattr(media, "PUBLIC_URL", "http://localhost:8000")
    render(world, {"kind": "asset", "id": "mara", "asset_type": "character"})
    assert client.get("/health").status_code == 200
    for path in ("/api/list_worlds", "/mcp"):
        assert client.post(path, json={}).status_code == 401
        assert client.post(path, json={}, headers={"x-api-key": "wrong"}).status_code == 401
    for headers in ({"x-api-key": KEY}, {"Authorization": f"Bearer {KEY}"}):
        assert client.post("/api/list_worlds", headers=headers).status_code == 200
    shown = actions.view_world(world)["assets"][0]["media"]
    assert client.get(shown["url"]).content[:2] == client.get(shown["thumb"]).content[:2] == b"\xff\xd8"
    assert client.get(f"/media/{shown['path']}").status_code == 403
    assert client.get(shown["url"].replace("signature=", "signature=0")).status_code == 403
    assert client.get(f"/media/assets/{world}/world.json", headers={"x-api-key": KEY}).status_code == 404
