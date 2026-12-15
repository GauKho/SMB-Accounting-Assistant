"""Doc anh hoa don tai len (core/ thuan): chan anh qua nhieu diem anh truoc khi giai nen."""

from __future__ import annotations

import io

from PIL import Image, UnidentifiedImageError

from core.errors import DomainError

MAX_IMAGE_PIXELS = 40_000_000


def load_image(data: bytes) -> Image.Image:
    try:
        img = Image.open(io.BytesIO(data))  # chi doc header, chua giai nen
        w, h = img.size
        if w * h > MAX_IMAGE_PIXELS:
            raise DomainError("FILE_TOO_LARGE", f"anh {w}x{h} vuot {MAX_IMAGE_PIXELS} diem anh")
        img.load()
        return img.convert("RGB")
    except DomainError:
        raise
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError, Image.DecompressionBombError) as e:
        raise DomainError("UNREADABLE", "anh hong hoac khong doc duoc") from e
