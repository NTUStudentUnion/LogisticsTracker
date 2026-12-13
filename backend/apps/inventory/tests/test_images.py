"""The processing pipeline on its own: what is accepted, what is refused, what is stripped."""

import contextlib
import io
import threading
import time

import pytest
from PIL import Image, ImageCms, PngImagePlugin

from apps.core.exceptions import DomainError
from apps.inventory import images

EXIF_ORIENTATION = 0x0112
EXIF_GPS_IFD = 0x8825


def opened(data: bytes) -> Image.Image:
    return Image.open(io.BytesIO(data))


def with_gps(orientation: int | None = None) -> Image.Exif:
    exif = Image.Exif()
    exif[0x010F] = "SecretCameraMaker"  # Make
    exif[0xA430] = "Jane Owner"  # CameraOwnerName
    gps = exif.get_ifd(EXIF_GPS_IFD)
    gps[1] = "N"
    gps[2] = (1.0, 20.0, 30.0)
    gps[3] = "E"
    gps[4] = (103.0, 41.0, 0.0)
    if orientation:
        exif[EXIF_ORIENTATION] = orientation
    return exif


def refusal(data: bytes) -> DomainError:
    with pytest.raises(DomainError) as caught:
        images.process_upload(data)
    return caught.value


# --- Accepted formats -----------------------------------------------------------------------------
@pytest.mark.parametrize("fmt", ["JPEG", "PNG", "WEBP"])
def test_jpeg_png_and_webp_are_accepted_and_come_out_as_two_webp_files(make_image, fmt):
    result = images.process_upload(make_image(fmt, size=(120, 80)))
    assert (result.width, result.height) == (120, 80)
    for blob in (result.full, result.thumb):
        assert opened(blob).format == "WEBP"
        assert blob[:4] == b"RIFF"
    assert opened(result.thumb).size == (120, 80)  # never enlarged


def test_a_phone_style_multi_picture_jpeg_is_accepted(make_image):
    first = Image.new("RGB", (64, 48), (10, 120, 200))
    second = Image.new("RGB", (32, 24), (200, 120, 10))
    out = io.BytesIO()
    first.save(out, "MPO", save_all=True, append_images=[second])
    assert opened(out.getvalue()).format == "MPO"
    result = images.process_upload(out.getvalue())
    assert (result.width, result.height) == (64, 48)  # the first picture


def test_big_photos_are_shrunk_to_the_two_sizes(make_image):
    result = images.process_upload(make_image("JPEG", size=(5000, 3000)))
    assert opened(result.full).size == (images.FULL_EDGE, 1229)
    assert opened(result.thumb).size == (images.THUMB_EDGE, 240)
    assert (result.width, result.height) == (images.FULL_EDGE, 1229)


def test_a_tall_photo_is_limited_by_its_longest_edge(make_image):
    result = images.process_upload(make_image("PNG", size=(1000, 4000)))
    assert opened(result.full).size == (512, images.FULL_EDGE)
    assert opened(result.thumb).size == (100, images.THUMB_EDGE)


def test_an_animated_image_contributes_its_first_frame_only():
    frames = [Image.new("RGB", (50, 40), colour) for colour in ("red", "green", "blue")]
    out = io.BytesIO()
    frames[0].save(
        out, "WEBP", save_all=True, append_images=frames[1:], duration=100, lossless=True
    )
    assert getattr(opened(out.getvalue()), "n_frames", 1) == 3
    result = images.process_upload(out.getvalue())
    stored = opened(result.full)
    assert getattr(stored, "n_frames", 1) == 1
    r, g, b = stored.convert("RGB").getpixel((25, 20))
    assert r > 200 and g < 60 and b < 60  # the red frame


def test_transparency_is_kept():
    source = Image.new("RGBA", (40, 40), (255, 0, 0, 0))
    out = io.BytesIO()
    source.save(out, "PNG")
    stored = opened(images.process_upload(out.getvalue()).full)
    assert stored.mode == "RGBA"
    assert stored.getpixel((5, 5))[3] == 0


@pytest.mark.parametrize("mode", ["P", "L", "LA", "CMYK"])
def test_other_colour_modes_are_converted(make_image, mode):
    fmt = "JPEG" if mode in {"L", "CMYK"} else "PNG"
    colour = {"P": 5, "L": 128, "LA": (128, 255), "CMYK": (10, 20, 30, 40)}[mode]
    result = images.process_upload(make_image(fmt, mode=mode, color=colour))
    assert opened(result.full).mode in {"RGB", "RGBA"}


# --- 16-bit greyscale (a scanner's or RAW export's PNG) -------------------------------------------
def grey_at(blob: bytes, xy=(5, 5)) -> int:
    r, g, b = opened(blob).convert("RGB").getpixel(xy)
    assert abs(r - g) <= 2 and abs(g - b) <= 2  # still grey
    return r


def test_a_16_bit_greyscale_png_keeps_its_brightness(make_image):
    data = make_image("PNG", size=(40, 30), mode="I;16", color=40000)
    assert opened(data).mode == "I;16"  # the source really is 16-bit
    result = images.process_upload(data)
    # 40000 of 65535 is mid-grey (156 of 255). Clipping instead of scaling made it solid white.
    for blob in (result.full, result.thumb):
        assert abs(grey_at(blob) - 156) <= 4


def test_a_16_bit_greyscale_png_keeps_its_tones(make_image):
    source = Image.new("I;16", (40, 20), 10000)
    # (Pasting a plain number into an I;16 picture does not store that number, so paste a picture.)
    source.paste(Image.new("I;16", (20, 20), 60000), (20, 0))
    assert (source.getpixel((5, 10)), source.getpixel((35, 10))) == (10000, 60000)
    out = io.BytesIO()
    source.save(out, "PNG")
    stored = images.process_upload(out.getvalue()).full
    dark, light = grey_at(stored, (5, 10)), grey_at(stored, (35, 10))
    assert abs(dark - 39) <= 4 and abs(light - 234) <= 4  # 10000 / 256 and 60000 / 256


def test_a_big_16_bit_greyscale_png_is_shrunk_and_scaled(make_image):
    data = make_image("PNG", size=(3000, 1500), mode="I;16", color=65535)
    result = images.process_upload(data)
    assert opened(result.full).size == (images.FULL_EDGE, 1024)
    assert grey_at(result.full, (100, 100)) >= 250  # full white stays white
    black = images.process_upload(make_image("PNG", mode="I;16", color=0))
    assert grey_at(black.full) <= 4  # and black stays black


def test_a_16_bit_greyscale_png_with_a_transparent_colour_stays_opaque(make_image):
    # The "transparent colour" is a 16-bit value an 8-bit picture cannot hold, so it is ignored.
    data = make_image("PNG", mode="I;16", color=40000, transparency=40000)
    assert opened(data).info.get("transparency") == 40000
    stored = opened(images.process_upload(data).full)
    assert stored.convert("RGBA").getpixel((5, 5))[3] == 255
    assert abs(grey_at(images.process_upload(data).full) - 156) <= 4


@pytest.mark.parametrize("mode", ["I", "I;16", "I;16L", "I;16B", "I;16N"])
def test_every_high_bit_grey_mode_is_scaled_not_clipped(mode):
    # Only `I;16` can come out of an accepted file today; the others are the same picture in
    # another byte order (or Pillow's older `I`), so check the pixel step directly.
    pixels = images._pixels_only(Image.new(mode, (8, 8), 40000))
    assert pixels.mode == "RGB"
    assert abs(pixels.getpixel((2, 2))[0] - 156) <= 1


# --- Refused input --------------------------------------------------------------------------------
def test_a_text_file_renamed_to_jpg_is_refused():
    error = refusal(b"This is not an image, whatever the file is called.\n" * 40)
    assert error.code == "unsupported_image_type"
    assert "JPEG, PNG or WebP" in error.message


def test_an_svg_is_refused():
    svg = b'<svg xmlns="http://www.w3.org/2000/svg" width="9" height="9"><script>1</script></svg>'
    assert refusal(svg).code == "unsupported_image_type"


@pytest.mark.parametrize("fmt", ["GIF", "BMP", "TIFF", "ICO"])
def test_other_image_formats_are_refused(make_image, fmt):
    kwargs = {"sizes": [(16, 16)]} if fmt == "ICO" else {}
    assert refusal(make_image(fmt, size=(32, 32), **kwargs)).code == "unsupported_image_type"


def test_a_truncated_jpeg_is_refused(make_image):
    data = make_image("JPEG", size=(800, 600), quality=95)
    assert refusal(data[: len(data) // 2]).code == "unreadable_image"


def test_a_truncated_png_is_refused(make_image):
    noisy = Image.effect_noise((400, 400), 80).convert("RGB")
    out = io.BytesIO()
    noisy.save(out, "PNG")
    data = out.getvalue()
    assert refusal(data[: len(data) // 2]).code == "unreadable_image"


def test_an_empty_file_is_refused():
    assert refusal(b"").code == "empty_file"


def test_an_oversize_upload_is_refused_with_413():
    error = refusal(b"\x00" * (images.MAX_UPLOAD_BYTES + 1))
    assert error.code == "file_too_large"
    assert error.status_code == 413
    assert "10 MB" in error.message


def test_a_file_of_exactly_the_limit_is_not_refused_for_its_size(make_image):
    png = make_image("PNG", size=(64, 48))
    # A decoder stops at the end of the image, so trailing bytes up to the limit are harmless.
    padded = png + b"\x00" * (images.MAX_UPLOAD_BYTES - len(png))
    assert len(padded) == images.MAX_UPLOAD_BYTES
    assert images.process_upload(padded).width == 64


def test_a_pixel_bomb_is_refused_before_it_is_decoded():
    # 48 megapixels as a 1-bit PNG: a few kilobytes on the wire, over the 40 megapixel cap.
    bomb = io.BytesIO()
    Image.new("1", (8000, 6000)).save(bomb, "PNG")
    assert len(bomb.getvalue()) < 100_000
    error = refusal(bomb.getvalue())
    assert error.code == "image_too_many_pixels"
    assert "40 megapixels" in error.message


def test_an_enormous_pixel_bomb_is_refused_too():
    # Past twice the cap Pillow raises DecompressionBombError itself rather than warning.
    bomb = io.BytesIO()
    Image.new("1", (10000, 9000)).save(bomb, "PNG")
    assert refusal(bomb.getvalue()).code == "image_too_many_pixels"


def test_the_pixel_limit_is_inclusive(make_image):
    # Exactly at the cap is fine: 8000 x 5000 = 40 megapixels.
    edge = io.BytesIO()
    Image.new("1", (8000, 5000)).save(edge, "PNG")
    assert images.process_upload(edge.getvalue()).width == images.FULL_EDGE


# --- Nothing from the original survives ---------------------------------------------------------
def test_exif_orientation_is_applied(make_image):
    # A 40 x 20 picture saved with orientation 6 must come out upright: 20 x 40.
    data = make_image("JPEG", size=(40, 20), exif=with_gps(orientation=6))
    result = images.process_upload(data)
    assert (result.width, result.height) == (20, 40)
    assert opened(result.full).size == (20, 40)


def test_the_orientation_really_moves_the_pixels():
    source = Image.new("RGB", (40, 20), "white")
    source.paste((255, 0, 0), (0, 0, 10, 10))  # a red square at the top left
    exif = Image.Exif()
    exif[EXIF_ORIENTATION] = 6  # rotate 90 degrees clockwise to display
    out = io.BytesIO()
    source.save(out, "PNG", exif=exif)
    stored = opened(images.process_upload(out.getvalue()).full).convert("RGB")
    # Rotated clockwise, the top-left square ends up at the top right of the 20 x 40 picture.
    r, g, b = stored.getpixel((15, 5))
    assert r > 200 and g < 80 and b < 80
    r, g, b = stored.getpixel((5, 5))
    assert min(r, g, b) > 200


def test_gps_and_every_other_exif_tag_is_stripped(make_image):
    data = make_image("JPEG", size=(80, 60), exif=with_gps())
    assert opened(data).getexif().get_ifd(EXIF_GPS_IFD)  # the source really carries a location
    result = images.process_upload(data)
    for blob in (result.full, result.thumb):
        stored = opened(blob)
        assert not dict(stored.getexif())
        assert not stored.getexif().get_ifd(EXIF_GPS_IFD)
        assert not {"exif", "icc_profile", "xmp"} & set(stored.info)
        assert b"EXIF" not in blob and b"XMP" not in blob and b"ICCP" not in blob
        assert b"SecretCameraMaker" not in blob and b"Jane Owner" not in blob


def test_other_metadata_is_stripped_from_png_and_jpeg(make_image):
    png = make_image("PNG", pnginfo=_text_chunk("top-secret-note"))
    jpeg = make_image("JPEG", comment=b"top-secret-note")
    for data in (png, jpeg):
        assert b"top-secret-note" in data
        result = images.process_upload(data)
        assert b"top-secret-note" not in result.full + result.thumb


def test_the_original_bytes_are_not_kept(make_image):
    data = make_image("JPEG", size=(64, 48))
    result = images.process_upload(data)
    assert data not in (result.full, result.thumb)
    assert result.full != data and result.thumb != data


def test_an_embedded_colour_profile_is_applied_then_dropped():
    profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    source = Image.new("RGB", (30, 30), (120, 60, 200))
    out = io.BytesIO()
    source.save(out, "PNG", icc_profile=profile)
    assert "icc_profile" in opened(out.getvalue()).info
    result = images.process_upload(out.getvalue())
    stored = opened(result.full)
    assert "icc_profile" not in stored.info
    assert b"ICCP" not in result.full
    r, g, b = stored.convert("RGB").getpixel((10, 10))
    assert abs(r - 120) < 12 and abs(g - 60) < 12 and abs(b - 200) < 12  # same colour (lossy WebP)


def test_a_broken_colour_profile_does_not_reject_the_photo():
    source = Image.new("RGB", (30, 30), (120, 60, 200))
    out = io.BytesIO()
    source.save(out, "JPEG", icc_profile=b"this is not an ICC profile")
    result = images.process_upload(out.getvalue())
    assert (result.width, result.height) == (30, 30)


def _text_chunk(text: str) -> PngImagePlugin.PngInfo:
    info = PngImagePlugin.PngInfo()
    info.add_text("Comment", text)
    return info


# --- One decode at a time per process -------------------------------------------------------------
def _watch_concurrency(monkeypatch, outcome=None):
    """Replace the decoder with one that records how many run together."""
    state = {"now": 0, "most": 0}
    guard = threading.Lock()

    def slow(data):
        with guard:
            state["now"] += 1
            state["most"] = max(state["most"], state["now"])
        try:
            time.sleep(0.05)
            if outcome is not None:
                raise outcome
            return images.ProcessedImage(b"full", b"thumb", 1, 1)
        finally:
            with guard:
                state["now"] -= 1

    monkeypatch.setattr(images, "_process", slow)
    return state


def _upload(data):
    with contextlib.suppress(DomainError):  # a refusal is an outcome here, not a thread failure
        images.process_upload(data)


def _upload_from_threads(count):
    threads = [threading.Thread(target=_upload, args=(b"x",)) for _ in range(count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
    assert not any(thread.is_alive() for thread in threads)


def test_a_process_decodes_one_photo_at_a_time_however_many_threads_upload(monkeypatch):
    state = _watch_concurrency(monkeypatch)
    _upload_from_threads(6)
    assert state["most"] == 1


def test_a_failed_decode_does_not_keep_the_next_upload_waiting(monkeypatch):
    state = _watch_concurrency(monkeypatch, outcome=ValueError("damaged"))
    _upload_from_threads(3)  # each refuses, none may leave the slot taken
    assert state["most"] == 1
    assert images._DECODING.acquire(timeout=1)
    images._DECODING.release()
    monkeypatch.undo()
    assert images.process_upload(make_png_bytes()).width == 4


def make_png_bytes():
    out = io.BytesIO()
    Image.new("RGB", (4, 4), (1, 2, 3)).save(out, "PNG")
    return out.getvalue()
