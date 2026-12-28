import yt_dlp
from yt_dlp.postprocessor.metadataparser import MetadataParserPP
import os
import re
from urllib.parse import parse_qs, urlsplit

# Services (e.g. NSSM running as LocalSystem) don't inherit the user PATH,
# so ffmpeg/deno installed per-user via winget aren't found. Set these env vars
# to point at them explicitly; otherwise yt-dlp falls back to searching PATH.
FFMPEG_LOCATION = os.environ.get("FFMPEG_LOCATION")  # ffmpeg.exe or its bin folder
DENO_PATH = os.environ.get("DENO_PATH")  # path to deno.exe

_VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")


class LinkError(ValueError):
    pass


def _video_url(link):
    """The plain address of the video a YouTube link leads to. Only its id is taken
    from the link: yt-dlp opens any address it's given, including devices on the
    home network, so it must never see what somebody typed."""
    link = link.strip()
    try:
        parts = urlsplit(link if "://" in link else f"https://{link}")
        host = (parts.hostname or "").lower()
    except ValueError:
        raise LinkError("That isn't a link to a YouTube video.")
    path = [p for p in parts.path.split("/") if p]
    video_id = parse_qs(parts.query).get("v", [""])[0]
    if host == "youtu.be":
        if path and path[0] != "watch":
            video_id = path[0]
    elif host == "youtube.com" or host.endswith(".youtube.com"):
        if len(path) > 1 and path[0] in ("shorts", "live", "embed", "v"):
            video_id = path[1]
        elif path != ["watch"]:
            video_id = ""
    else:
        video_id = ""
    if not _VIDEO_ID.fullmatch(video_id):
        raise LinkError("That isn't a link to a YouTube video.")
    return f"https://www.youtube.com/watch?v={video_id}"


def convertToMp3(url, dir, bitrate):
    url = _video_url(url)
    ydl_opts = {
        "format": "bestaudio/best",
        "outtmpl": os.path.join(dir, "%(title)s.%(ext)s"),
        "writethumbnail": True,
        "postprocessors": [
            # blank the description/synopsis tags -- otherwise the whole video
            # description (links, lyrics, promo text) gets stuffed into the MP3
            {
                "key": "MetadataParser",
                "when": "pre_process",
                "actions": [
                    (MetadataParserPP.Actions.INTERPRET, "", "(?P<meta_description>)"),
                    (MetadataParserPP.Actions.INTERPRET, "", "(?P<meta_synopsis>)"),
                ],
            },
            # YouTube thumbnails are usually webp; MP3 cover art needs jpg
            {
                "key": "FFmpegThumbnailsConvertor",
                "format": "jpg",
                "when": "before_dl",
            },
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": bitrate,
            },
            # writes title / artist / album / date tags (ID3)
            {
                "key": "FFmpegMetadata",
                "add_metadata": True,
            },
            # embeds the thumbnail as cover art, then deletes the image file
            {
                "key": "EmbedThumbnail",
            },
        ],
        "noplaylist": True,
        # nor may a video page send yt-dlp on to some other site
        "allowed_extractors": ["youtube"],
        "quiet": True,
        "js_runtimes": {"deno": {"path": DENO_PATH} if DENO_PATH else {}},
    }
    if FFMPEG_LOCATION:
        ydl_opts["ffmpeg_location"] = FFMPEG_LOCATION

    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(url, download=True)
        filename = ydl.prepare_filename(info)
        return filename.rsplit(".", 1)[0] + ".mp3"

