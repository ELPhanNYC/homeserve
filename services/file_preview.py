import codecs
import io
import os
import threading
from PIL import Image, ImageOps
import services.image_formatter  # noqa: F401 -- registers the HEIC decoder
from services.file_share import ShareError

# Only these types are ever sent for display. Anything else (.html above all)
# could run as part of HomeServe if the browser opened it, so it either goes out
# as plain text or can only be downloaded.
_INLINE = {
    "image": {
        "jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png", "gif": "image/gif",
        "webp": "image/webp", "bmp": "image/bmp", "avif": "image/avif", "svg": "image/svg+xml",
    },
    "video": {"mp4": "video/mp4", "m4v": "video/mp4", "webm": "video/webm", "mov": "video/quicktime"},
    "audio": {
        "mp3": "audio/mpeg", "wav": "audio/wav", "m4a": "audio/mp4", "aac": "audio/aac",
        "ogg": "audio/ogg", "opus": "audio/ogg", "flac": "audio/flac",
    },
    "pdf": {"pdf": "application/pdf"},
}
# browsers mostly can't show these, so they're converted to JPEG on the way out
_CONVERTED = {"heic": "HEIF", "heif": "HEIF", "tif": "TIFF", "tiff": "TIFF"}
_TEXT = set("""
    txt md log csv tsv json xml yaml yml toml ini conf cfg env srt vtt sql
    html htm css js ts jsx tsx py rb go rs c h cpp hpp cs java kt php sh bat ps1
""".split())

_KINDS = {ext: kind for kind, exts in _INLINE.items() for ext in exts}
_KINDS.update({ext: "image" for ext in _CONVERTED})
_KINDS.update({ext: "text" for ext in _TEXT})

MAX_TEXT_BYTES = 512 * 1024
_MAX_IMAGE_SIDE = 2560
_MAX_CONVERT_BYTES = 100 * 1024 * 1024
# decoding a photo takes real CPU and memory; paging quickly through an album
# shouldn't be able to swamp the server
_convert_slots = threading.Semaphore(2)


def _ext(name):
    return os.path.splitext(name)[1][1:].lower()


def previewKind(name):
    """'image', 'video', 'audio', 'pdf', 'text', or None if it can't be shown."""
    return _KINDS.get(_ext(name))


def inlineType(name):
    """MIME type for a file the browser can show as it is, else None."""
    ext = _ext(name)
    return _INLINE.get(_KINDS.get(ext), {}).get(ext)


def readText(path):
    """(text, truncated) for the first part of a text file."""
    with open(path, "rb") as f:
        data = f.read(MAX_TEXT_BYTES + 1)
    truncated = len(data) > MAX_TEXT_BYTES
    data = data[:MAX_TEXT_BYTES]
    # Windows tools often save UTF-16, always with a byte order mark
    utf16 = data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE))
    decoder = codecs.getincrementaldecoder("utf-16" if utf16 else "utf-8-sig")(errors="replace")
    # not final when truncated: the cut may fall in the middle of a character
    return decoder.decode(data, final=not truncated), truncated


def convertImage(path):
    """JPEG bytes for an image format browsers can't display."""
    if os.path.getsize(path) > _MAX_CONVERT_BYTES:
        raise ShareError(415, "That image is too large to preview.")
    with _convert_slots:
        try:
            # naming the format keeps Pillow from trying its other decoders on
            # whatever somebody uploaded with this extension
            with Image.open(path, formats=[_CONVERTED[_ext(path)]]) as im:
                im.thumbnail((_MAX_IMAGE_SIDE, _MAX_IMAGE_SIDE))
                im = ImageOps.exif_transpose(im).convert("RGB")
                buf = io.BytesIO()
                im.save(buf, "JPEG", quality=85)
                return buf.getvalue()
        except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
            raise ShareError(415, "That image couldn't be read.")
