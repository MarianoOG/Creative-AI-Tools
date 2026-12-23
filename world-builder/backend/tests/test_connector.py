"""The MCP server, through an MCP client: from a world to a clip, what is refused, and who gets in (models are faked)."""

import asyncio
import base64
import io
import hashlib
import json
import re
import threading
import uuid
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient
from mcp import Client
from PIL import Image

from app.assets import generation, video
from app.connector import access, jobs, media, sign_in
from app.connector.server import APP_URI, mcp
from app.main import app
from app.settings import DATA_DIR
from tests.test_story import CLIPS, calls  # noqa: F401 (fixture)


def use(tool, **arguments):
    async def run():
        async with Client(mcp) as client:
            return await client.call_tool(tool, arguments)
    return asyncio.run(run())


def text(result):
    assert not result.is_error, result.content[0].text
    return json.loads(result.content[0].text)


def refused(result):
    assert result.is_error
    return result.content[0].text


def mp4(seconds=2, size=(320, 180)):
    """A real video, so its frames can be read."""
    import av
    buffer = io.BytesIO()
    with av.open(buffer, "w", format="mp4") as container:
        stream = container.add_stream("mpeg4", rate=10)
        context = stream.codec_context
        context.width, context.height, context.pix_fmt = *size, "yuv420p"
        for number in range(seconds * 10):
            frame = av.VideoFrame.from_image(Image.new("RGB", size, (number * 10 % 255, 90, 90)))
            container.mux(stream.encode(frame))
        container.mux(stream.encode())
    return buffer.getvalue()


@pytest.fixture
def renders(monkeypatch):
    """Runware, faked: every image costs $0.04 and every clip is a two-second video."""
    sent = []

    def image(task):
        sent.append(task)
        buffer = io.BytesIO()
        Image.effect_noise((task["width"] // 2, task["height"] // 2), 80).convert("RGB").save(buffer, "JPEG")
        return buffer.getvalue(), 0.04

    def clip(prompt, references, duration, model, ratio="16:9"):
        sent.append({"prompt": prompt, "references": references})
        return mp4(), None
    monkeypatch.setattr(generation, "_runware_bytes", image)
    monkeypatch.setattr(video, "_runware_video", clip)
    return sent


def new_world(style="flat_2d"):
    return text(use("save_world", world=f"w{uuid.uuid4().hex[:8]}", create=True, style=style))["world"]


def test_from_a_world_to_a_clip(calls, renders):
    world = new_world()
    shown = use("view_world", world=world)
    assert shown.structured_content["style"].startswith("Modern flat 2D")  # the preset's text, not its name
    assert "Create the characters" in text(shown)["next_steps"][0]

    saved = text(use("save_assets", world=world, assets=[
        {"type": "character", "name": "Mara", "description": "A girl."},
        {"type": "location", "name": "Kitchen", "description": "A kitchen."},
        {"type": "object", "name": "Nothing"}]))
    assert saved["done"] == ["created mara", "created kitchen"] and len(saved["failed"]) == 1

    images = [{"kind": "asset", "id": "mara", "asset_type": "character"},
              {"kind": "asset", "id": "mara", "asset_type": "character", "variation": "older", "change": "Grey hair."},
              {"kind": "asset", "id": "kitchen", "asset_type": "location"}]
    assert "over the budget" in refused(use("generate", world=world, targets=images, budget_usd=0.01)) and not renders
    started = use("generate", world=world, targets=images, budget_usd=0.15)
    assert text(started)["started"] == ["mara (original) (older)", "kitchen (panorama)"]
    waited = text(use("wait_for_renders", world=world, seconds=20))
    assert not waited["still_rendering"] and [job["error"] for job in waited["done"]] == [None, None]
    assert waited["spent_usd"] == 0.12
    mara, kitchen = use("view_world", world=world).structured_content["assets"]
    assert mara["variations"] == ["original", "older"] and mara["preferred"] == "original"
    assert kitchen["variations"] == ["panorama"]

    created = text(use("save_script", world=world, text=CLIPS))
    piece, (arrival, garden) = created["piece"], created["clips"]
    assert piece == "pilot" and arrival["title"] == "Arrival" and not calls
    clip = {"kind": "clip", "id": arrival["id"]}
    assert "Check this clip first" in refused(use("generate", world=world, piece=piece, targets=[clip], budget_usd=5))

    checked = text(use("check_piece", world=world, piece=piece))
    assert checked["checked_now"] == 2
    assert checked["results"][0]["check"]["text_leaves_out"] == ["Camera"]
    assert checked["results"][0]["check"]["build_elsewhere"] == [{"kind": "voice_over", "what": "Hello?"}]
    assert text(use("check_piece", world=world, piece=piece))["checked_now"] == 0  # nothing changed since

    edited = text(use("edit_piece", world=world, piece=piece, clips=[{"id": arrival["id"], "seconds": 6}]))
    assert edited["clips"][0]["price_usd"] == 0.48
    shot = use("view_piece", world=world, piece=piece).structured_content["scenes"][0]["shots"][0]["id"]
    text(use("generate", world=world, piece=piece, budget_usd=0.6, targets=[clip, {"kind": "frame", "id": shot}]))
    assert {job["error"] for job in text(use("wait_for_renders", world=world, seconds=20))["done"]} == {None}
    view = use("view_piece", world=world, piece=piece).structured_content
    assert view["clips"][0]["media"]["path"].endswith(".mp4") and view["scenes"][0]["shots"][0]["frame"] == "current"

    seen = use("look", world=world, piece=piece, targets=[clip, {"kind": "frame", "id": shot}])
    sheet, frame = (block for block in seen.content if block.type == "image")
    assert Image.open(io.BytesIO(base64.b64decode(sheet.data))).size[0] > 900  # 4 frames wide
    assert len(sheet.data) + len(frame.data) < 150_000

    # Removing a shot that has a frame is asked first.
    shorter = CLIPS.replace("Mara walks in.\n\n", "")
    asked = text(use("save_script", world=world, piece=piece, text=shorter))
    assert asked["saved"] is False and asked["changes"]["unlinked"]["frames"] == 1
    assert text(use("save_script", world=world, piece=piece, text=shorter, confirm_removals=True))["saved"]
    version = use("view_piece", world=world, piece=piece).structured_content["versions"][0]
    text(use("save_script", world=world, piece=piece, restore_version=version))
    assert "Mara walks in." in use("view_piece", world=world, piece=piece).structured_content["script"]


def test_a_still_piece_is_checked_by_scene(calls, renders):
    world = new_world()
    piece = text(use("save_script", world=world, title="Book", type="still", text="INT. HALL - DAY\n\nMara waits.\n"))["piece"]
    result, = text(use("check_piece", world=world, piece=piece))["results"]
    assert result["shots"][0]["text_leaves_out"] == ["Camera angle"]


def test_the_same_render_never_runs_twice(monkeypatch, renders):
    world = new_world()
    text(use("save_assets", world=world, assets=[{"type": "object", "name": "lantern", "description": "Brass."}]))
    release, quick = threading.Event(), generation._runware_bytes
    monkeypatch.setattr(generation, "_runware_bytes", lambda task: release.wait(20) and quick(task))
    target = [{"kind": "asset", "id": "lantern", "asset_type": "object"}]
    try:
        first = use("generate", world=world, targets=target, budget_usd=1)
        assert first.structured_content["rendering"][0]["unit"] == "lantern"
        assert "already rendering" in refused(use("generate", world=world, targets=target, budget_usd=1))
        assert "Something is rendering" in refused(use("remove", world=world, what="world"))
    finally:
        release.set()
    assert text(use("wait_for_renders", world=world, seconds=20))["done"][0]["error"] is None
    assert len(renders) == 1


def test_a_failed_render_is_reported(monkeypatch):
    world = new_world()
    text(use("save_assets", world=world, assets=[{"type": "object", "name": "lantern", "description": "Brass."}]))

    def broken(task):
        raise RuntimeError("no credits left")
    monkeypatch.setattr(generation, "_runware_bytes", broken)
    assert "no credits left" in refused(use("generate", world=world, budget_usd=1, targets=[
        {"kind": "asset", "id": "lantern", "asset_type": "object"}]))
    assert "no credits left" in jobs.results(world)[0]["error"]


def test_the_app_is_one_self_contained_page():
    async def read():
        async with Client(mcp) as client:
            return (await client.read_resource(APP_URI)).contents[0]
    page = asyncio.run(read())
    assert page.mime_type == "text/html;profile=mcp-app"
    assert "globalThis.App=" in page.text and "/*EXT_APPS*/" not in page.text and "<script src" not in page.text


def test_files_come_in_pieces_and_only_media(tmp_path):
    clip = DATA_DIR / "assets" / "pieces_test.mp4"
    clip.parent.mkdir(parents=True, exist_ok=True)
    clip.write_bytes(bytes(range(256)) * 1000)
    joined, offset = "", 0
    while offset is not None:
        part = use("get_media", path="assets/pieces_test.mp4", offset=offset).structured_content
        joined, offset = joined + part["data"], part["next"]
    assert base64.b64decode(joined, validate=True) == clip.read_bytes()
    (DATA_DIR / "assets" / "notes.txt").write_text("private")
    for path in ("assets/notes.txt", "../../etc/passwd", "assets/nope.mp4"):
        refused(use("get_media", path=path))


def test_with_a_key_nothing_opens_without_it(monkeypatch):
    monkeypatch.setattr(access, "API_KEY", "secret")
    monkeypatch.setattr(access, "PUBLIC_URL", "https://wb.example")
    client = TestClient(app)
    assert client.get("/health").status_code == 200
    for path in ("/worlds", "/docs", "/openapi.json", "/media/../worlds"):
        assert client.get(path).status_code in (401, 403), path
    assert client.post("/mcp", json={}).status_code == 401
    assert client.get("/worlds", headers={"x-api-key": "wrong"}).status_code == 401
    assert client.get("/worlds", headers={"x-api-key": "secret"}).status_code == 200
    assert client.get("/worlds", headers={"authorization": "Bearer secret"}).status_code == 200

    Image.new("RGB", (2000, 1000)).save(DATA_DIR / "a frame.jpg")
    link = access.link("a frame.jpg").removeprefix("https://wb.example")
    assert client.get(link).status_code == 200
    assert Image.open(io.BytesIO(client.get(link + "&thumb=true").content)).width == media.THUMBNAIL_SIDE
    assert client.get(link, headers={"range": "bytes=0-9"}).status_code == 206  # what a video player asks for
    assert client.get(link[:-1] + ("0" if link[-1] != "0" else "1")).status_code == 403
    assert client.get(link.replace("a%20frame", "other")).status_code == 403
    assert not access.link_is_valid("a frame.jpg", 1, access._signature("a frame.jpg", 1))  # expired


def test_mcp_answers_over_http():
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
    headers = {"accept": "application/json, text/event-stream", "mcp-protocol-version": "2025-06-18"}
    with TestClient(app, base_url="http://localhost:8000") as client:
        tools = client.post("/mcp", json=body, headers=headers).json()["result"]["tools"]
        assert {"view_world", "save_script", "check_piece", "generate", "look"} <= {tool["name"] for tool in tools}
        # With no key, a page on another site cannot reach it through a name that resolves to this computer.
        assert client.post("/mcp", json=body, headers={**headers, "host": "evil.example"}).status_code == 421


def test_reference_images_reach_the_render(renders):
    world = new_world()
    text(use("save_assets", world=world, assets=[{"type": "object", "name": "lantern", "description": "Brass."}]))
    asset = {"world": world, "asset_type": "object", "name": "lantern"}
    lantern = {"kind": "asset", "id": "lantern", "asset_type": "object"}

    def picture(colour):
        buffer = io.BytesIO()
        Image.new("RGBA", (1600, 800), colour).save(buffer, "PNG")
        return base64.b64encode(buffer.getvalue()).decode()

    def held():
        return [ref["name"] for ref in use("view_world", world=world).structured_content["assets"][0]["references"]]

    def render():
        text(use("generate", world=world, targets=[lantern], budget_usd=1))
        assert text(use("wait_for_renders", world=world, seconds=20))["done"][0]["error"] is None
        return renders[-1].get("inputs", {}).get("referenceImages", [])

    # Before there is an image they wait on the asset, and its first image keeps them.
    added = use("edit_references", **asset, add=picture("red"))
    assert not added.is_error and len(held()) == 1
    seen = use("look", world=world, targets=[{**lantern, "kind": "reference"}])
    image, = (block for block in seen.content if block.type == "image")
    assert Image.open(io.BytesIO(base64.b64decode(image.data))).size == (1024, 512)
    assert len(render()) == 1 and len(held()) == 1

    # After it they belong to that image, for when it is regenerated.
    use("edit_references", **asset, add=picture("blue"))
    assert len(render()) == 2
    first, second = held()
    use("edit_references", **asset, remove=first)
    assert held() == [second] and len(render()) == 1

    assert "not an image" in refused(use("edit_references", **asset, add=base64.b64encode(b"text").decode()))
    for _ in range(3):
        assert not use("edit_references", **asset, add=picture("green")).is_error
    assert "at most 4" in refused(use("edit_references", **asset, add=picture("green")))


def test_signing_in_with_oauth(monkeypatch):
    key, base = "k" * 64, "http://localhost:8000"
    monkeypatch.setattr(access, "API_KEY", key)
    monkeypatch.setattr(access, "PUBLIC_URL", base)
    monkeypatch.setattr(app.router, "routes", [*app.router.routes, *sign_in.routes()])
    client = TestClient(app, base_url=base, follow_redirects=False, raise_server_exceptions=False)
    back = "https://chat.example/callback"

    # A client with no access is told where to sign in.
    refusal = client.post("/mcp", json={})
    where = re.search('resource_metadata="(.+)"', refusal.headers["www-authenticate"]).group(1)
    resource = client.get(where).json()
    assert refusal.status_code == 401 and resource["resource"] == f"{base}/mcp"
    server = client.get("/.well-known/oauth-authorization-server").json()
    assert server["code_challenge_methods_supported"] == ["S256"]
    assert [server["issuer"]] == resource["authorization_servers"] == [base]  # to the letter: clients compare it

    def register(uri=back, method="none"):
        return client.post(server["registration_endpoint"], json={
            "redirect_uris": [uri], "client_name": "<b>Chat</b>", "token_endpoint_auth_method": method})
    for bad in ("http://chat.example/callback", "javascript://x/%0aalert(1)"):
        assert register(bad).status_code == 400
    client_id = register().json()["client_id"]

    verifier = "v" * 50
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")

    def ask(**changes):
        return client.get(server["authorization_endpoint"], params={
            "client_id": client_id, "redirect_uri": back, "response_type": "code", "code_challenge": challenge,
            "code_challenge_method": "S256", "state": "s1", "resource": f"{base}/mcp", **changes})
    assert ask(redirect_uri="https://evil.example/").status_code == 400
    assert "invalid_target" in ask(resource="https://other.example/mcp").headers["location"]
    page = ask().headers["location"]
    shown = client.get(page)
    assert "chat.example" in shown.text and "<b>Chat" not in shown.text
    sealed = parse_qs(urlsplit(page).query)["request"][0]
    assert client.post("/sign-in", data={"request": sealed, "key": "wrong"}).status_code == 403
    assert client.post("/sign-in", data={"request": sealed[:-1] + "x", "key": key}).status_code == 400

    def code():
        answer = client.post("/sign-in", data={"request": sealed, "key": key}).headers["location"]
        assert answer.startswith(back)
        query = parse_qs(urlsplit(answer).query)
        assert query["state"] == ["s1"] and query["iss"] == [base]
        return query["code"][0]

    def token(**form):
        return client.post(server["token_endpoint"], data={"client_id": client_id, **form})
    grant = {"grant_type": "authorization_code", "redirect_uri": back}
    assert token(**grant, code=code(), code_verifier="w" * 50).status_code == 400
    once = code()
    tokens = token(**grant, code=once, code_verifier=verifier).json()
    assert token(**grant, code=once, code_verifier=verifier).status_code == 400
    other = register("https://other.example/callback").json()["client_id"]
    refresh = {"grant_type": "refresh_token", "refresh_token": tokens["refresh_token"]}
    assert client.post("/token", data={**refresh, "client_id": other}).status_code == 400
    tokens = token(**refresh).json()

    def status(path, sent):
        return client.post(path, json={}, headers={"authorization": f"Bearer {sent}"}).status_code
    # The token opens MCP and nothing else; no other sealed text opens it. (Past the key, /mcp fails: it is not started.)
    assert status("/mcp", tokens["access_token"]) != 401
    assert status("/worlds", tokens["access_token"]) == 401
    for not_access in (tokens["refresh_token"], once, client_id, sealed):
        assert status("/mcp", not_access) == 401
    expired = access.seal("access", {}, -1)
    assert status("/mcp", expired) == 401
    monkeypatch.setattr(access, "API_KEY", "n" * 64)  # a new key signs everyone out
    assert status("/mcp", tokens["access_token"]) == 401
