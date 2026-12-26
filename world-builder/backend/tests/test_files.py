"""The data folder and uploads: folders left half made, and pictures as they are meant to be seen."""

import base64
from io import BytesIO

from PIL import Image

from app import actions, worlds


def uploaded(world: str, image: Image.Image, form: str, **options) -> Image.Image:
    """``image`` as kept after an upload."""
    buffer = BytesIO()
    image.save(buffer, form, **options)
    name = actions.add_reference(world, "character", "mara", base64.b64encode(buffer.getvalue()).decode())
    return Image.open(worlds.world_folder(world) / "references" / name)


def test_a_first_world_left_half_made_does_not_block_the_app(tmp_path, monkeypatch):
    monkeypatch.setattr(worlds, "WORLDS_DIR", tmp_path)
    (tmp_path / "default").mkdir()  # stopped between the folder and its world.json
    assert worlds.list_worlds() == ["default"]
    assert worlds.read_world("default")["style"] == ""


def test_a_transparent_upload_gets_a_white_background(world):
    for image in (Image.new("RGBA", (20, 20), (0, 0, 0, 0)), Image.new("LA", (20, 20), (0, 0))):
        assert min(uploaded(world, image, "PNG").getpixel((5, 5))) > 250


def test_a_phone_photo_is_kept_upright(world):
    photo = Image.new("RGB", (40, 20))
    exif = photo.getexif()
    exif[0x112] = 6  # taken upright: turn it a quarter to show it
    assert uploaded(world, photo, "JPEG", exif=exif).size == (20, 40)
