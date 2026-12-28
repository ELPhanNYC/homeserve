import codecs
import io
import os
import threading
import time
from collections import OrderedDict
from datetime import datetime
from PIL import Image, ImageOps, features
import services.image_formatter as images  # also registers the HEIC decoder
import services.db as db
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
_CONVERTED = {"heic", "heif", "tif", "tiff"}
_PIL_FORMATS = ["JPEG", "PNG", "GIF", "WEBP", "BMP", "HEIF", "TIFF"]
if features.check("avif"):  # needs a recent Pillow
    _PIL_FORMATS.append("AVIF")
_TEXT = set("""
    txt md log csv tsv json xml yaml yml toml ini conf cfg env srt vtt sql
    html htm css js ts jsx tsx py rb go rs c h cpp hpp cs java kt php sh bat ps1
""".split())

_KINDS = {ext: kind for kind, exts in _INLINE.items() for ext in exts}
_KINDS.update({ext: "image" for ext in _CONVERTED})
_KINDS.update({ext: "text" for ext in _TEXT})

MAX_TEXT_BYTES = 512 * 1024
_MAX_IMAGE_SIDE = 2560
_MAX_IMAGE_BYTES = 100 * 1024 * 1024
_MAX_PIXELS = 64_000_000  # about 200 MB of memory while decoding
# decoding a photo takes real CPU and memory; paging quickly through an album
# shouldn't be able to swamp the server
_convert_slots = threading.Semaphore(2)
# separate, so opening one photo doesn't queue behind a page of thumbnails
_thumb_slots = threading.Semaphore(2)

_THUMB_SIDE = 400
_MAX_THUMBS = 1500  # roughly 30 MB
_thumbs = OrderedDict()
_thumbs_lock = threading.Lock()

_EXIF_IFD, _DATE_TAKEN = 0x8769, 36867
_date_slots = threading.Semaphore(2)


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


def _render(path, side, quality):
    """JPEG bytes of an image, scaled down to fit a side x side square."""
    if os.path.getsize(path) > _MAX_IMAGE_BYTES:
        raise ShareError(415, "That image is too large to preview.")
    try:
        # naming the formats keeps Pillow from trying its other decoders on
        # whatever somebody uploaded with an image extension
        with Image.open(path, formats=_PIL_FORMATS) as im:
            # JPEGs can be decoded at reduced size; the rest need full memory
            if im.format not in ("JPEG", "MPO") and im.width * im.height > _MAX_PIXELS:
                raise ShareError(415, "That image is too large to preview.")
            im.thumbnail((side, side))
            im = images._normalize_mode(ImageOps.exif_transpose(im), "JPEG")
            buf = io.BytesIO()
            im.save(buf, "JPEG", quality=quality)
            return buf.getvalue()
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        raise ShareError(415, "That image couldn't be read.")


def _read_date_taken(path):
    if os.path.getsize(path) > _MAX_IMAGE_BYTES:
        return None
    with Image.open(path, formats=_PIL_FORMATS) as im:
        # Pillow decodes the entire picture to look for EXIF at a PNG's very end
        if im.format == "PNG" and "exif" not in im.info:
            return None
        text = im.getexif().get_ifd(_EXIF_IFD).get(_DATE_TAKEN)
    # cameras without a set clock write zeros or spaces, which strptime refuses
    return datetime.strptime(str(text).strip("\0 "), "%Y:%m:%d %H:%M:%S").isoformat()


def _has_date(entry):
    return not entry["is_dir"] and previewKind(entry["name"]) == "image" and _ext(entry["name"]) != "svg"


def _save_dates(rows):
    with db.connect() as con:
        con.executemany("INSERT OR REPLACE INTO photo_dates (name, mtime_ns, size, taken) VALUES (?, ?, ?, ?)", rows)


def addDates(folder, entries, seconds=None):
    """Set "taken" on each entry of a folder listing: when a photo was taken, like
    '2026-07-04T15:30:00', or None if it doesn't say. It's the time on the
    camera's clock; most photos don't name a timezone.

    Dates are remembered, so each photo is opened once. Returns how many are left
    to read if that takes longer than the given number of seconds."""
    unread = []
    with db.connect() as con:
        for e in entries:
            e["taken"] = None
            if not _has_date(e):
                continue
            row = con.execute("SELECT taken FROM photo_dates WHERE name = ? AND mtime_ns = ? AND size = ?",
                              (e["name"], e["mtime_ns"], e["size"])).fetchone()
            if row:
                e["taken"] = row[0]
            else:
                unread.append(e)

    started = time.monotonic()
    rows = []
    try:
        for i, e in enumerate(unread):
            if seconds is not None and time.monotonic() - started > seconds:
                return len(unread) - i
            try:
                with _date_slots:
                    e["taken"] = _read_date_taken(os.path.join(folder, e["name"]))
            except OSError as error:
                if error.errno is not None:
                    continue  # a problem with the drive or file, so don't remember it
                # otherwise Pillow can't read it, and never will
            except Exception:
                pass  # damaged metadata fails in many ways, and it's never worth an error
            rows.append((e["name"], e["mtime_ns"], e["size"], e["taken"]))
            if len(rows) >= 100:
                _save_dates(rows)
                rows = []
        return 0
    finally:
        if rows:
            _save_dates(rows)


def convertImage(path):
    """JPEG bytes for an image format browsers can't display."""
    with _convert_slots:
        return _render(path, _MAX_IMAGE_SIDE, 85)


def thumbnail(path):
    """Small JPEG of any supported photo, remembered until the file changes."""
    if previewKind(path) != "image":
        raise ShareError(415, "That type of file has no thumbnail.")
    st = os.stat(path)
    key = (path, st.st_mtime_ns, st.st_size)
    with _thumbs_lock:
        if key in _thumbs:
            _thumbs.move_to_end(key)
            return _thumbs[key]
    with _thumb_slots:
        data = _render(path, _THUMB_SIDE, 78)
    with _thumbs_lock:
        _thumbs[key] = data
        while len(_thumbs) > _MAX_THUMBS:
            _thumbs.popitem(last=False)
    return data
