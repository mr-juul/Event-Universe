"""Content-addressed file storage. Keys are derived from the SHA-256 of the original, so the same image is stored
once. ``LocalMediaStore`` keeps files on disk; an object-storage implementation only needs the same four methods
(``put``, ``get``, ``exists``, ``delete``) and the same keys, so website components never change."""
from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path

_KEY = re.compile(r"^(originals/[0-9a-f]{2}/[0-9a-f]{64}\.(jpg|png|webp)|"
                  r"variants/[0-9a-f]{2}/[0-9a-f]{64}/(thumb|card|hero)\.(webp|jpg|png))$")
EXT = {"jpeg": "jpg", "png": "png", "webp": "webp"}


class StoreError(ValueError):
    pass


def original_key(sha256: str, fmt: str) -> str:
    return f"originals/{sha256[:2]}/{sha256}.{EXT[fmt]}"


def variant_key(sha256: str, variant: str, fmt: str) -> str:
    return f"variants/{sha256[:2]}/{sha256}/{variant}.{EXT[fmt]}"


class LocalMediaStore:
    def __init__(self, root: Path):
        self.root = Path(root).resolve()

    def path(self, key: str) -> Path:
        if not _KEY.match(key or ""):
            raise StoreError("invalid storage key")
        path = (self.root / key).resolve()
        if self.root not in path.parents:
            raise StoreError("storage key outside the media root")
        return path

    def put(self, key: str, data: bytes) -> None:
        path = self.path(key)
        if path.exists():
            return  # content-addressed: an existing file already holds these bytes
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".upload-")
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
            os.replace(tmp, path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise

    def get(self, key: str) -> bytes:
        return self.path(key).read_bytes()

    def exists(self, key: str) -> bool:
        return self.path(key).is_file()

    def delete(self, key: str) -> None:
        self.path(key).unlink(missing_ok=True)
