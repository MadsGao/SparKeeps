"""Stage 5. Only the bridge sees authorized cache bytes. No network or path input to codecs."""

from hashlib import sha256
from io import BytesIO
import struct
import warnings
import zlib

from PIL import Image, ImageOps

MAX_INPUT_BYTES = 16 * 1024**2
_LIMITS = {"cover": (960, 512 * 1024), "avatar": (192, 96 * 1024)}
_KINDS = {
    "itemCover": "cover",
    "feedCover": "cover",
    "itemAvatar": "avatar",
    "feedAvatar": "avatar",
    "creatorAvatar": "avatar",
    "accountAvatar": "avatar",
}


def _category(kind):
    if isinstance(kind, str):
        if kind in _LIMITS:
            return kind
        if kind in _KINDS:
            return _KINDS[kind]
    raise ValueError("Unknown asset kind")


def _webp(data, *, clean):
    if data[:4] != b"RIFF" or data[8:12] != b"WEBP" or int.from_bytes(data[4:8], "little") + 8 != len(data):
        raise ValueError("Invalid WebP")
    offset = 12
    chunks = []
    while offset < len(data):
        tag = data[offset : offset + 4]
        size = int.from_bytes(data[offset + 4 : offset + 8], "little")
        end = offset + 8 + size
        if not size or end > len(data) or (size % 2 and data[end : end + 1] != b"\0"):
            raise ValueError("Invalid WebP chunk")
        if clean:
            if tag == b"VP8X" and (size != 10 or data[offset + 8 : offset + 12] != b"\x10\0\0\0"):
                raise ValueError("Unsupported WebP flags")
            chunks.append(tag)
            if len(chunks) > 3:
                raise ValueError("Unexpected WebP chunks")
        elif tag in (b"ANIM", b"ANMF"):
            raise ValueError("Animation not supported")
        offset = end + size % 2
    if clean and chunks not in ([b"VP8 "], [b"VP8L"], [b"VP8X", b"ALPH", b"VP8 "]):
        raise ValueError("Expected metadata-free WebP")


def _decode(data, edge, *, clean):
    """Check envelope and dimensions before loading pixels. Never forward source bytes."""
    formats = ["WEBP"] if clean else ["JPEG", "PNG", "WEBP"]
    if clean or data.startswith(b"RIFF"):
        _webp(data, clean=clean)
    elif data.startswith(b"\x89PNG\r\n\x1a\n"):
        if not data.endswith(b"\0\0\0\0IEND\xaeB\x60\x82"):
            raise ValueError("Incomplete PNG")
    elif not (data.startswith(b"\xff\xd8") and data.endswith(b"\xff\xd9")):
        raise ValueError("Unsupported source")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", UserWarning)
            with Image.open(BytesIO(data), formats=formats) as image:
                if (
                    max(image.size) > edge
                    or image.width * image.height > 24_000_000
                    or getattr(image, "is_animated", False)
                    or (image.format == "PNG" and "loop" in image.info)
                ):
                    raise ValueError("Invalid dimensions or frame count")
                if clean:
                    image.load()
                    return image.size
                if image.format == "PNG":
                    image.verify()
            with Image.open(BytesIO(data), formats=formats) as image:
                image.load()
                ImageOps.exif_transpose(image, in_place=True)
                pixels = image.convert("RGBA" if image.has_transparency_data else "RGB")
                pixels.info.clear()
                return pixels
    except (
        OSError,
        SyntaxError,
        ValueError,
        OverflowError,
        Image.DecompressionBombError,
        UserWarning,
        IndexError,
        TypeError,
        struct.error,
        zlib.error,
        EOFError,
    ) as exc:
        raise ValueError("Invalid asset image") from exc


def validate_asset(data: bytes, kind: str) -> dict:
    edge, limit = _LIMITS[_category(kind)]
    if not isinstance(data, bytes) or not 0 < len(data) <= limit:
        raise ValueError("Invalid asset size")
    width, height = _decode(data, edge, clean=True)
    return dict(digest=sha256(data).hexdigest(), width=width, height=height, bytes=len(data))


def encode_asset(raw: bytes, kind: str) -> bytes:
    edge, limit = _LIMITS[_category(kind)]
    if not isinstance(raw, bytes) or not 0 < len(raw) <= MAX_INPUT_BYTES:
        raise ValueError("Invalid source size")
    image = _decode(raw, 12000, clean=False)
    # Try full dimensions first. Alpha can dominate size even at lower quality.
    for bound in (edge, edge * 3 // 4, edge // 2):
        scale = min(1, bound / max(image.size))
        size = tuple(max(1, round(v * scale)) for v in image.size)
        preview = image if size == image.size else image.resize(size, Image.Resampling.LANCZOS)
        for quality in (84, 74, 62):
            output = BytesIO()
            preview.save(output, "WEBP", quality=quality, method=4)
            if output.tell() <= limit:
                data = output.getvalue()
                validate_asset(data, kind)
                return data
    raise ValueError("Cannot fit preview")
