"""The backend from outside: the actions over HTTP, the MCP tools and their app, files and the key."""

import base64
import json

import pytest
from conftest import SCRIPT, jpeg, render, shots
from fastapi.testclient import TestClient
from mcp.server.mcpserver.exceptions import ToolError

from app import actions, main, media, tools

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
    assert started["structuredContent"]["view"] == "world" and said(started)["started"] == ["mara (original)"]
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


def test_the_app_is_one_page_that_loads_nothing():
    page = tools._app_html()
    assert "globalThis.App=" in page and "/*EXT_APPS*/" not in page and "<script src" not in page


def test_the_app_adds_references_and_loads_files(world, use):
    view = use("edit_references", world=world, asset_type="character", name="mara",
               add=base64.b64encode(jpeg()).decode())["structuredContent"]
    reference = view["assets"][0]["references"][0]
    assert use("get_media", path=reference["media"]["path"])["structuredContent"]["next"] is None
    view = use("edit_references", world=world, asset_type="character", name="mara", remove=reference["name"])
    assert view["structuredContent"]["assets"][0]["references"] == []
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
