"""prepare_image() on synthetic images, for the Pillow major-version bump.

Every image is generated here from pixels; no real picture is read. The test
covers the Pillow calls the module makes (open, verify, exif_transpose,
thumbnail, convert, paste, JPEG save) across formats, modes and the limits.
"""
from io import BytesIO

import pytest
from PIL import Image

from core.ai_media.errors import DescriptionError
from core.ai_media.image_input import prepare_image


def _encode(image, fmt, **kw):
    out = BytesIO()
    image.save(out, format=fmt, **kw)
    return out.getvalue()


def _decoded(result):
    with Image.open(BytesIO(result.data)) as image:
        return image.format, image.mode, image.size


@pytest.mark.parametrize("fmt, mode", [
    ("PNG", "RGB"), ("PNG", "RGBA"), ("PNG", "L"), ("PNG", "P"), ("PNG", "LA"),
    ("JPEG", "RGB"), ("JPEG", "L"), ("WEBP", "RGB"), ("WEBP", "RGBA")])
def test_supported_stills_become_a_jpeg(fmt, mode):
    image = Image.new(mode, (120, 80), "red" if mode in ("RGB", "RGBA", "P") else 128)
    result = prepare_image(_encode(image, fmt))
    assert result.mime == "image/jpeg" and (result.width, result.height) == (120, 80)
    assert _decoded(result) == ("JPEG", "RGB", (120, 80))


@pytest.mark.parametrize("fmt", ["GIF", "BMP", "TIFF", "ICO"])
def test_other_formats_are_refused(fmt):
    image = Image.new("RGB", (32, 32), "blue")
    with pytest.raises(DescriptionError) as raised:
        prepare_image(_encode(image, fmt))
    assert "media_format" in str(raised.value) or raised.value.args == ("media_format",)


def test_transparency_is_composited_on_white_not_black():
    image = Image.new("RGBA", (16, 16), (255, 0, 0, 0))     # fully transparent
    result = prepare_image(_encode(image, "PNG"))
    with Image.open(BytesIO(result.data)) as decoded:
        r, g, b = decoded.convert("RGB").getpixel((8, 8))
    assert min(r, g, b) > 240


def test_exif_orientation_is_applied_and_metadata_is_stripped():
    image = Image.new("RGB", (60, 30), "green")
    exif = Image.Exif()
    exif[0x0112] = 6                                           # rotate 90
    exif[0x010F] = "Synthetic Camera Make"
    data = _encode(image, "JPEG", exif=exif)
    result = prepare_image(data)
    assert (result.width, result.height) == (30, 60)
    assert b"Synthetic Camera Make" not in result.data
    assert b"Exif" not in result.data[:64]


def test_large_images_are_reduced_per_profile():
    image = Image.new("RGB", (4000, 1000), "white")
    data = _encode(image, "PNG")
    assert prepare_image(data, "fast").width == 2048
    assert prepare_image(data, "balanced").width == 3072


def test_animated_images_need_first_frame_permission():
    frames = [Image.new("RGB", (20, 20), c) for c in ("red", "blue")]
    data = _encode(frames[0], "WEBP", save_all=True, append_images=frames[1:], duration=50, loop=0)
    with pytest.raises(DescriptionError):
        prepare_image(data)
    assert (prepare_image(data, first_frame=True).width) == 20


def test_a_decompression_bomb_is_refused_without_decoding_it():
    from core.ai_media import image_input
    big = Image.new("1", (20000, 20000))                        # compresses to a few KB
    data = _encode(big, "PNG")
    assert len(data) < 1_000_000
    with pytest.raises(DescriptionError):
        prepare_image(data)
    assert image_input.MAX_PIXELS < 20000 * 20000


@pytest.mark.parametrize("data", [b"", b"not an image", b"\x89PNG\r\n\x1a\n" + b"\0" * 20,
                                  b"\xff\xd8\xff" + b"\0" * 40])
def test_garbage_and_truncated_data_is_refused(data):
    with pytest.raises(DescriptionError):
        prepare_image(data)


def test_a_truncated_png_is_refused():
    image = Image.effect_noise((200, 200), 80).convert("RGB")
    data = _encode(image, "PNG")
    with pytest.raises(DescriptionError):
        prepare_image(data[: len(data) // 2])
