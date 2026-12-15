"""load_image: decode an uploaded invoice photo safely (spec 5.1)."""

import io

import pytest
from PIL import Image

from core.errors import DomainError
from core.images import MAX_IMAGE_PIXELS, load_image


def _png(img) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def test_load_image_returns_rgb():
    img = load_image(_png(Image.new("L", (40, 30), 200)))
    assert img.mode == "RGB" and img.size == (40, 30)


def test_load_image_rejects_pixel_bomb():
    assert MAX_IMAGE_PIXELS == 40_000_000
    data = _png(Image.new("1", (8000, 6000)))
    with pytest.raises(DomainError) as e:
        load_image(data)
    assert e.value.code == "FILE_TOO_LARGE"


def test_load_image_corrupt():
    with pytest.raises(DomainError) as e:
        load_image(b"\xff\xd8\xff\xe0" + b"rac" * 50)
    assert e.value.code == "UNREADABLE"
