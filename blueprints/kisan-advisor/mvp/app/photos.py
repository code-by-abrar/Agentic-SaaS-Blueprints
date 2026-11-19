"""Checking and preparing crop photos before they go anywhere.

Every photo is opened, checked and re-encoded by our own code:

- Only real JPEG, PNG or WebP images are accepted (the bytes are checked, not the file name).
- Phone photos are rotated upright using their EXIF orientation.
- All metadata is dropped. Phone photos usually carry the GPS location of the
  farm and the phone model; neither should reach the model or our database.
- The long edge is shrunk to `max_edge` pixels. Image tokens grow with pixel
  area, so this is the biggest cost control for a vision agent.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import io
from dataclasses import dataclass

from PIL import Image, ImageOps, UnidentifiedImageError

# MPO is what many phones (Samsung, iPhone "JPEG") save: a JPEG with extra frames.
ALLOWED_FORMATS = frozenset({"JPEG", "MPO", "PNG", "WEBP"})
MIN_EDGE = 64
MAX_PIXELS = 40_000_000  # refuse "decompression bombs" before decoding them
JPEG_QUALITY = 85


class PhotoError(ValueError):
    """A photo we can't use. The message is shown to the farmer (Roman Urdu)."""


@dataclass(frozen=True)
class ProcessedPhoto:
    data: bytes
    width: int
    height: int
    sha256: str
    media_type: str = "image/jpeg"

    @property
    def base64(self) -> str:
        return base64.standard_b64encode(self.data).decode("ascii")


def decode_base64(value: str) -> bytes:
    """Accept plain base64 or a browser data URL ("data:image/jpeg;base64,...")."""
    if value.startswith("data:"):
        _, _, value = value.partition(",")
    try:
        return base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError):
        raise PhotoError("Photo theek se upload nahi hui. Dobara bhejein.") from None


def prepare_photo(raw: bytes, *, max_bytes: int, max_edge: int) -> ProcessedPhoto:
    if not raw:
        raise PhotoError("Photo khali hai. Dobara bhejein.")
    if len(raw) > max_bytes:
        raise PhotoError(f"Photo bohat bari hai ({len(raw) // 1_000_000} MB). {max_bytes // 1_000_000} MB se chhoti bhejein.")

    try:
        image = Image.open(io.BytesIO(raw))
        image_format = image.format
        width, height = image.size
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError):
        raise PhotoError("Ye file photo nahi lagti. JPG, PNG ya WebP photo bhejein.") from None

    if image_format not in ALLOWED_FORMATS:
        raise PhotoError("Ye photo ki qisam nahi chalti. JPG, PNG ya WebP photo bhejein.")
    if width * height > MAX_PIXELS:
        raise PhotoError("Photo ka size bohat bara hai. Camera ki aam setting se photo lein.")
    if min(width, height) < MIN_EDGE:
        raise PhotoError("Photo bohat chhoti hai. Patti ke qareeb se nayi photo lein.")

    try:
        image.load()
        image = ImageOps.exif_transpose(image)
        image = _to_rgb(image)
        image.thumbnail((max_edge, max_edge), Image.Resampling.LANCZOS)
        out = io.BytesIO()
        # No `exif=` argument: the saved JPEG carries no metadata at all.
        image.save(out, format="JPEG", quality=JPEG_QUALITY, optimize=True)
    except (OSError, ValueError, Image.DecompressionBombError):
        raise PhotoError("Photo khul nahi saki (shayad poori upload nahi hui). Dobara bhejein.") from None

    data = out.getvalue()
    return ProcessedPhoto(data=data, width=image.width, height=image.height, sha256=hashlib.sha256(data).hexdigest())


def _to_rgb(image: Image.Image) -> Image.Image:
    """JPEG has no transparency: put transparent PNGs on a white background."""
    if image.mode in ("RGBA", "LA") or (image.mode == "P" and "transparency" in image.info):
        rgba = image.convert("RGBA")
        background = Image.new("RGB", rgba.size, (255, 255, 255))
        background.paste(rgba, mask=rgba.getchannel("A"))
        return background
    return image.convert("RGB")
