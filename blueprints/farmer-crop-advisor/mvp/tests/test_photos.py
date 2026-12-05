"""Photo checks: only real images get through, and they leave with no location data and a capped size."""

import base64
import io

import pytest
from PIL import ExifTags, Image

from app import photos
from app.photos import PhotoError, decode_base64, prepare_photo
from tests.fakes import photo_bytes

LIMITS = {"max_bytes": 8_000_000, "max_edge": 1568}


def opened(data: bytes) -> Image.Image:
    return Image.open(io.BytesIO(data))


def test_large_photo_is_shrunk_to_the_max_edge_and_saved_as_jpeg() -> None:
    result = prepare_photo(photo_bytes(size=(4000, 3000)), **LIMITS)
    assert (result.width, result.height) == (1568, 1176)
    assert result.media_type == "image/jpeg"
    assert opened(result.data).format == "JPEG"


def test_small_photo_is_not_enlarged() -> None:
    result = prepare_photo(photo_bytes(size=(800, 600)), **LIMITS)
    assert (result.width, result.height) == (800, 600)


@pytest.mark.parametrize("fmt", ["PNG", "WEBP"])
def test_png_and_webp_are_accepted(fmt) -> None:
    assert opened(prepare_photo(photo_bytes(fmt=fmt), **LIMITS).data).format == "JPEG"


def test_transparent_png_gets_a_white_background() -> None:
    raw = photo_bytes(fmt="PNG", mode="RGBA", color=(0, 0, 0, 0))
    image = opened(prepare_photo(raw, **LIMITS).data)
    assert image.mode == "RGB"
    assert image.getpixel((10, 10)) == pytest.approx((255, 255, 255), abs=2)


def test_metadata_and_gps_location_are_removed() -> None:
    exif = Image.Exif()
    exif[ExifTags.Base.Model] = "TestPhone 9"
    gps = exif.get_ifd(ExifTags.IFD.GPSInfo)
    gps[ExifTags.GPS.GPSLatitudeRef] = "N"
    gps[ExifTags.GPS.GPSLatitude] = (31.0, 30.0, 0.0)
    raw = photo_bytes(exif=exif.tobytes())
    assert opened(raw).getexif().get_ifd(ExifTags.IFD.GPSInfo)  # the input really has a location

    result = prepare_photo(raw, **LIMITS)
    assert len(opened(result.data).getexif()) == 0
    assert b"Exif" not in result.data and b"TestPhone" not in result.data


def test_phone_rotation_is_applied() -> None:
    exif = Image.Exif()
    exif[ExifTags.Base.Orientation] = 6  # "rotate 90°", as phones save portrait photos
    result = prepare_photo(photo_bytes(size=(400, 200), exif=exif.tobytes()), **LIMITS)
    assert (result.width, result.height) == (200, 400)


def test_same_photo_gives_the_same_hash() -> None:
    raw = photo_bytes()
    assert prepare_photo(raw, **LIMITS).sha256 == prepare_photo(raw, **LIMITS).sha256
    assert prepare_photo(raw, **LIMITS).sha256 != prepare_photo(photo_bytes(color=(1, 2, 3)), **LIMITS).sha256


@pytest.mark.parametrize(
    "raw",
    [
        b"",
        b"this is not an image",
        b"%PDF-1.7 fake pdf",
        photo_bytes()[:200],  # a cut-off upload: header only
    ],
)
def test_broken_or_non_image_files_are_refused(raw) -> None:
    with pytest.raises(PhotoError):
        prepare_photo(raw, **LIMITS)


def test_unsupported_format_is_refused() -> None:
    with pytest.raises(PhotoError, match="type"):
        prepare_photo(photo_bytes(fmt="GIF", mode="P", color=1), **LIMITS)


def test_file_over_the_byte_limit_is_refused() -> None:
    with pytest.raises(PhotoError, match="too large"):
        prepare_photo(photo_bytes(), max_bytes=100, max_edge=1568)


def test_tiny_image_is_refused() -> None:
    with pytest.raises(PhotoError, match="too small"):
        prepare_photo(photo_bytes(size=(40, 40)), **LIMITS)


def test_huge_pixel_count_is_refused_before_decoding(monkeypatch) -> None:
    monkeypatch.setattr(photos, "MAX_PIXELS", 100 * 100)
    with pytest.raises(PhotoError, match="dimensions"):
        prepare_photo(photo_bytes(size=(200, 200)), **LIMITS)


def test_decode_accepts_plain_base64_and_data_urls() -> None:
    raw = photo_bytes()
    encoded = base64.standard_b64encode(raw).decode()
    assert decode_base64(encoded) == raw
    assert decode_base64("data:image/jpeg;base64," + encoded) == raw


def test_decode_refuses_invalid_base64() -> None:
    with pytest.raises(PhotoError):
        decode_base64("not*base64!")
