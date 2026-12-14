"""Equipment photo processing: untrusted bytes in, two clean WebP derivatives out.

Nothing the client says is believed. The file is decoded by Pillow by its *content* (the file name
and declared type are never looked at), is limited to JPEG, PNG and WebP, is refused if it would
decode to too many pixels, has its EXIF orientation applied, and is then rebuilt from its pixels
alone and re-encoded. The original bytes are never kept, so every piece of metadata (GPS location,
camera and owner details, thumbnails, XMP) is gone by construction rather than by stripping.

Two derivatives come out, both WebP: `full` (longest edge at most 2048 px) and `thumb` (at most
400 px). Animated or multi-frame images contribute their first frame only.
"""

import io
import math
import threading
import warnings
from dataclasses import dataclass

from PIL import Image, ImageCms, ImageOps, UnidentifiedImageError

from apps.core.exceptions import DomainError

MAX_IMAGES_PER_ITEM = 8
CAPTION_MAX_LENGTH = 120

MAX_UPLOAD_BYTES = 10 * 1024 * 1024
# The multipart envelope (boundaries, headers, a caption) around a file of MAX_UPLOAD_BYTES.
MAX_REQUEST_BYTES = MAX_UPLOAD_BYTES + 64 * 1024
# Decoded size cap. A 40 megapixel RGB image is about 120 MB decoded (a 10 MB PNG can legitimately
# hold far more pixels than this), and processing one peaks at roughly 200 MB over the process's own
# memory (350 MB for RGBA). Each worker process decodes one photo at a time (`_DECODING`, below), so
# the worst case is one such peak per worker, not per thread: see "Memory" in deploy/README.md and
# backend/apps/inventory/AGENTS.md ("Equipment photos") before raising this.
MAX_PIXELS = 40_000_000

FULL_EDGE = 2048
THUMB_EDGE = 400
FULL_QUALITY = 82
THUMB_QUALITY = 80

CONTENT_TYPE = "image/webp"
SIZES = ("thumb", "full")

# What may be uploaded, matched against Pillow's own detection of the content.
ALLOWED_FORMATS = ("JPEG", "PNG", "WEBP")
# Phone cameras write multi-picture JPEGs, which Pillow reports as MPO. They are still JPEGs and
# their first frame is the photo, so they are accepted as JPEG.
_ACCEPTED = frozenset({*ALLOWED_FORMATS, "MPO"})

# Greyscale modes with more than 8 bits a pixel. Of the formats we accept only PNG can produce one
# (a 16-bit greyscale PNG is `I;16`); the rest are listed so any byte order is scaled, not clipped.
_HIGH_BIT_MODES = frozenset({"I", "I;16", "I;16L", "I;16B", "I;16N"})

ACCEPTED_TYPES_TEXT = "JPEG, PNG or WebP"

# Make Pillow's own decompression-bomb guard agree with our cap (it warns above this and raises
# above twice this). `process_upload` turns both into a normal rejection.
Image.MAX_IMAGE_PIXELS = MAX_PIXELS

# One decode at a time in this process. With threaded workers (the Cloud Run image runs gunicorn's
# `gthread`) several uploads could otherwise decode together and add their peaks, so a worker's
# memory would depend on its thread count; with this it depends on the photo alone. It also keeps
# the `warnings.catch_warnings()` in `process_upload`, which changes process-wide state, from being
# entered by two threads at once. A waiting upload costs only time: a decode takes about a second.
_DECODING = threading.Lock()


@dataclass(frozen=True)
class ProcessedImage:
    full: bytes
    thumb: bytes
    width: int
    height: int


def _reject(message: str, code: str, status_code: int | None = None) -> DomainError:
    return DomainError(message, code=code, status_code=status_code)


def too_large_upload() -> DomainError:
    limit = MAX_UPLOAD_BYTES // (1024 * 1024)
    return _reject(
        f"That file is too big. Photos can be up to {limit} MB each.", "file_too_large", 413
    )


def process_upload(data: bytes) -> ProcessedImage:
    """Validate and re-encode an uploaded photo. Raises `DomainError` with a message that is safe
    to show to the person who uploaded it."""
    if not data:
        raise _reject("That file is empty.", "empty_file")
    if len(data) > MAX_UPLOAD_BYTES:
        raise too_large_upload()
    try:
        with _DECODING, warnings.catch_warnings():
            # Pillow only *warns* between the cap and twice the cap; treat that as a refusal too.
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            return _process(data)
    except DomainError:
        raise
    except (Image.DecompressionBombError, Image.DecompressionBombWarning):
        raise _too_many_pixels() from None
    except UnidentifiedImageError:
        raise _unsupported_type() from None
    except Exception:  # Pillow raises many different types for damaged input
        raise _reject(
            "That image could not be read. It may be damaged or incomplete. "
            "Try exporting it again as a JPEG or PNG.",
            "unreadable_image",
        ) from None


def _unsupported_type() -> DomainError:
    return _reject(f"Only {ACCEPTED_TYPES_TEXT} photos can be uploaded.", "unsupported_image_type")


def _too_many_pixels() -> DomainError:
    megapixels = MAX_PIXELS // 1_000_000
    return _reject(
        f"That image has too many pixels (the limit is {megapixels} megapixels). "
        "Shrink it and try again.",
        "image_too_many_pixels",
    )


def _process(data: bytes) -> ProcessedImage:
    # `formats` makes Pillow try only the readers we allow, so a GIF, an SVG or a text file renamed
    # .jpg is "unidentified" however it was named.
    with Image.open(io.BytesIO(data), formats=list(ALLOWED_FORMATS)) as source:
        if source.format not in _ACCEPTED:
            raise _unsupported_type()
        width, height = source.size  # from the header: nothing is decoded yet
        if width * height > MAX_PIXELS:
            raise _too_many_pixels()
        _decode_smaller(source)
        # Decode the first frame now, so a truncated file fails here. Working on that one decoded
        # picture in place (no copies) keeps the peak memory of a 40 megapixel PNG near its size.
        source.load()
        ImageOps.exif_transpose(source, in_place=True)
        source.thumbnail((FULL_EDGE, FULL_EDGE), Image.Resampling.LANCZOS)
        full = _pixels_only(source)
    # `full` holds just the pixels, so nothing of `source` (its info, tags, profile) comes along.
    thumb = full.copy()
    thumb.thumbnail((THUMB_EDGE, THUMB_EDGE), Image.Resampling.LANCZOS)
    return ProcessedImage(
        full=_encode(full, FULL_QUALITY),
        thumb=_encode(thumb, THUMB_QUALITY),
        width=full.width,
        height=full.height,
    )


def _decode_smaller(image: Image.Image) -> None:
    """Let the JPEG decoder shrink the picture while reading it (by 2, 4 or 8) when the result
    would still be at least FULL_EDGE: much less memory and time for a big camera photo."""
    longest = max(image.size)
    if (
        image.format not in {"JPEG", "MPO"}
        or image.mode not in {"RGB", "L"}
        or longest <= FULL_EDGE
    ):
        return
    scale = FULL_EDGE / longest
    image.draft(image.mode, (math.ceil(image.width * scale), math.ceil(image.height * scale)))


def _pixels_only(image: Image.Image) -> Image.Image:
    """A new RGB or RGBA image holding just the pixels, in sRGB.

    A phone's wide-gamut colour profile is applied before it is dropped, so colours stay right
    without keeping the profile. Building a fresh image (rather than deleting known metadata keys)
    means nothing unknown can survive.
    """
    if image.mode in _HIGH_BIT_MODES:
        image = _to_eight_bit(image)
    has_alpha = image.mode in {"RGBA", "LA", "PA"} or "transparency" in image.info
    image = _to_srgb(image)
    mode = "RGBA" if has_alpha else "RGB"
    if image.mode != mode:
        image = image.convert(mode)
    return Image.frombytes(mode, image.size, image.tobytes())


def _to_eight_bit(image: Image.Image) -> Image.Image:
    """An 8-bit grey copy of a 16-bit (or 32-bit integer) grey picture, brightness kept.

    A scanner or RAW export can write a 16-bit greyscale PNG, which Pillow reads as `I;16`. Pillow's
    own `convert` clips every value above 255, so such a photo would come out solid white (and the
    original is never kept, so it could not be recovered). Dividing by 256 first maps 0..65535 onto
    0..255. The other byte orders and `I` (which Pillow used to give 16-bit PNGs) are folded into
    `I` first, so they scale the same way.

    A PNG's single "transparent colour" is a 16-bit value, which an 8-bit picture cannot hold
    exactly, so it is dropped: the picture stays opaque rather than keying out a band of greys.
    """
    if image.mode not in {"I", "I;16"}:
        image = image.convert("I")
    grey = image.point(lambda value: value / 256).convert("L")
    grey.info.pop("transparency", None)
    return grey


def _to_srgb(image: Image.Image) -> Image.Image:
    profile = image.info.get("icc_profile")
    if not profile or image.mode not in {"RGB", "RGBA", "CMYK"}:
        return image
    try:
        return ImageCms.profileToProfile(
            image,
            ImageCms.ImageCmsProfile(io.BytesIO(profile)),
            ImageCms.createProfile("sRGB"),
            outputMode="RGB" if image.mode == "CMYK" else image.mode,
        )
    except (ImageCms.PyCMSError, OSError, ValueError):
        return image  # a broken profile is not worth refusing the photo for


def _encode(image: Image.Image, quality: int) -> bytes:
    out = io.BytesIO()
    image.save(out, "WEBP", quality=quality, method=4)
    return out.getvalue()
