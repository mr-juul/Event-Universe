"""Image validation and optimisation.

Validation uses only the standard library: the format is decided by magic bytes (JPEG, PNG, WebP only; never SVG,
GIF or anything the extension claims), dimensions come from the file header, and size and pixel limits are
enforced before any decoder runs. Optimisation needs a decoder: when Pillow is available (optional, see
docs/IMAGE_PIPELINE.md) responsive variants are produced as WebP plus a JPEG fallback; without it the original is
served as is. The original bytes are always stored unchanged."""
from __future__ import annotations

import hashlib
import io
import os
import struct
from dataclasses import dataclass

MAX_BYTES = 15 * 1024 * 1024
MAX_PIXELS = 40_000_000
MIN_WIDTH, MIN_HEIGHT = 200, 120
VARIANTS = {"thumb": 480, "card": 960, "hero": 1920}


class ImageError(ValueError):
    pass


@dataclass(frozen=True)
class ImageInfo:
    format: str
    width: int
    height: int
    size: int
    sha256: str


@dataclass(frozen=True)
class Variant:
    name: str
    format: str
    data: bytes
    width: int
    height: int


def sniff(data: bytes) -> str | None:
    if data[:3] == b"\xff\xd8\xff":
        return "jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def _png_size(data: bytes) -> tuple[int, int]:
    if data[12:16] != b"IHDR":
        raise ImageError("damaged PNG header")
    return struct.unpack(">II", data[16:24])


def _jpeg_size(data: bytes) -> tuple[int, int]:
    i = 2
    while i + 9 < len(data):
        if data[i] != 0xFF:
            i += 1
            continue
        marker = data[i + 1]
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            i += 2
            continue
        length = struct.unpack(">H", data[i + 2:i + 4])[0]
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            height, width = struct.unpack(">HH", data[i + 5:i + 9])
            return width, height
        i += 2 + length
    raise ImageError("no JPEG frame header")


def _webp_size(data: bytes) -> tuple[int, int]:
    chunk = data[12:16]
    if chunk == b"VP8 ":
        w, h = struct.unpack("<HH", data[26:30])
        return w & 0x3FFF, h & 0x3FFF
    if chunk == b"VP8L":
        b = data[21:25]
        return 1 + (((b[1] & 0x3F) << 8) | b[0]), 1 + (((b[3] & 0xF) << 10) | (b[2] << 2) | ((b[1] & 0xC0) >> 6))
    if chunk == b"VP8X":
        return 1 + int.from_bytes(data[24:27], "little"), 1 + int.from_bytes(data[27:30], "little")
    raise ImageError("unknown WebP chunk")


def inspect(data: bytes) -> ImageInfo:
    if not data:
        raise ImageError("the file is empty")
    if len(data) > MAX_BYTES:
        raise ImageError(f"the file is larger than {MAX_BYTES // (1024 * 1024)} MB")
    fmt = sniff(data)
    if fmt is None:
        raise ImageError("only JPEG, PNG and WebP images are accepted")
    try:
        width, height = {"png": _png_size, "jpeg": _jpeg_size, "webp": _webp_size}[fmt](data)
    except (struct.error, IndexError):
        raise ImageError("the image header is damaged") from None
    if width < MIN_WIDTH or height < MIN_HEIGHT:
        raise ImageError(f"the image is smaller than {MIN_WIDTH}×{MIN_HEIGHT} pixels")
    if width * height > MAX_PIXELS:
        raise ImageError("the image has too many pixels")
    return ImageInfo(fmt, width, height, len(data), hashlib.sha256(data).hexdigest())


class StdlibProcessor:
    """No decoder available: originals are validated and served unchanged."""
    name = "stdlib"

    def verify(self, data: bytes, info: ImageInfo) -> None:
        return None

    def variants(self, data: bytes, info: ImageInfo) -> list[Variant]:
        return []


class PillowProcessor:
    """Optional: Pillow decodes (with its decompression-bomb guard), strips metadata from variants and writes WebP
    and JPEG at fixed widths without upscaling."""
    name = "pillow"

    def __init__(self):
        from PIL import Image  # noqa: F401  (imported lazily: optional dependency)
        self.Image = Image
        Image.MAX_IMAGE_PIXELS = MAX_PIXELS

    def verify(self, data: bytes, info: ImageInfo) -> None:
        try:
            with self.Image.open(io.BytesIO(data)) as img:
                img.verify()
                if (img.width, img.height) != (info.width, info.height):
                    raise ImageError("the image header does not match its content")
        except ImageError:
            raise
        except Exception as exc:  # any decoder error means the file is not a safe image
            raise ImageError(f"the image cannot be decoded ({type(exc).__name__})") from None

    def variants(self, data: bytes, info: ImageInfo) -> list[Variant]:
        from PIL import ImageOps
        out = []
        with self.Image.open(io.BytesIO(data)) as source:
            img = ImageOps.exif_transpose(source).convert("RGB")
        for name, width in VARIANTS.items():
            target = min(width, img.width)
            height = round(img.height * target / img.width)
            resized = img if target == img.width else img.resize((target, height), self.Image.LANCZOS)
            for fmt, options in (("webp", {"quality": 80, "method": 4}),
                                 ("jpeg", {"quality": 82, "optimize": True, "progressive": True})):
                buffer = io.BytesIO()
                resized.save(buffer, "WEBP" if fmt == "webp" else "JPEG", **options)
                out.append(Variant(name, fmt, buffer.getvalue(), target, height))
        return out


def get_processor():
    if os.environ.get("EVENT_UNIVERSE_IMAGE_PROCESSOR", "").strip().lower() == "stdlib":
        return StdlibProcessor()
    try:
        return PillowProcessor()
    except ImportError:
        return StdlibProcessor()
