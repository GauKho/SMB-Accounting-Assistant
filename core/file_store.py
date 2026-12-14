"""Luu tru file local, dia chi theo noi dung (sha256). core/ thuan.

Ten file: <sha256><suffix> (vd: abc...def.xml), URI: local:<ten file>.
Chi phep doc ten file khop bieu thuc chinh quy da dinh (64 ky tu hex, dau cham, mo rong 1-5 ky tu).
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

from core.errors import DomainError

FILENAME_RE = re.compile(r"^[0-9a-f]{64}\.\w{1,5}$")
ALLOWED_SUFFIXES = frozenset({".xml", ".pdf"})


class LocalFileStore:
    """File store voi goc la mot thu muc local."""

    def __init__(self, root: Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def save(self, data: bytes, suffix: str) -> str:
        """Luu data, tra URI `local:<sha256><suffix>`. Chi nhan .xml va .pdf."""
        if suffix not in ALLOWED_SUFFIXES:
            raise ValueError(f"Duoi file khong ho tro: {suffix!r}")
        digest = hashlib.sha256(data).hexdigest()
        filename = f"{digest}{suffix}"
        (self.root / filename).write_bytes(data)
        return f"local:{filename}"

    def read(self, uri: str) -> bytes:
        """Doc lai du lieu theo URI."""
        if not isinstance(uri, str) or not uri.startswith("local:"):
            raise DomainError("FILE_NOT_ALLOWED", f"URI khong ho tro: {uri!r}")
        name = uri[len("local:"):]
        if FILENAME_RE.match(name) is None:
            raise DomainError("FILE_NOT_ALLOWED", f"Ten file khong duoc phep: {name!r}")
        return (self.root / name).read_bytes()
