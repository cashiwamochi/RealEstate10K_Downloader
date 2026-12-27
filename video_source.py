"""Download one video-only stream per YouTube ID into a caller-owned directory."""

import re
import shutil
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlsplit


def youtube_id(url: str) -> str:
    """Accept the dataset's watch URLs and short links, never arbitrary download URLs."""
    parts = urlsplit(url)
    host = parts.hostname
    if host in {"youtube.com", "www.youtube.com", "m.youtube.com"} and parts.path == "/watch":
        value = parse_qs(parts.query).get("v", [""])[0]
    elif host == "youtu.be":
        value = parts.path.removeprefix("/")
    else:
        value = ""
    if parts.scheme not in {"https", "http"} or not re.fullmatch(r"[\w-]{11}", value, re.ASCII):
        raise ValueError("Expected a YouTube watch URL on the first line")
    return value


def download_error(message: str) -> str:
    # A network exception can include a signed media URL. Keep it out of the logs.
    message = re.sub(r"https?://\S+", "<url>", message)
    for pattern, category in (
        ("private video", "private"),
        ("requested format is not available", "no matching format"),
        ("403|forbidden|sign in|access denied", "access denied"),
        ("video unavailable|removed|not available", "unavailable"),
        ("timed out|timeout", "timeout"),
    ):
        if re.search(pattern, message, re.IGNORECASE):
            return f"{category}: {message}"
    return message


class DownloadLogger:
    """Surface yt-dlp warnings, leaving errors to the caller's failure report."""

    def debug(self, message):
        pass

    def warning(self, message):
        print(download_error(message), file=sys.stderr)

    def error(self, message):
        pass  # extract_info raises DownloadError with the same message.


def download(video_id: str, directory: Path) -> Path:
    try:
        from yt_dlp import YoutubeDL
        from yt_dlp.utils import DownloadError
    except ImportError as exc:
        raise RuntimeError("Install yt-dlp with python -m pip install -r requirements.txt") from exc

    runtimes = {name: {} for name in ("deno", "node") if shutil.which(name)}
    if not runtimes:
        raise RuntimeError("Install Deno or Node.js 22+ and make it available on PATH")

    options = {
        "format": "bestvideo[protocol=https]/bestvideo",
        "paths": {"home": str(directory)},
        "outtmpl": "source.%(ext)s",
        "noplaylist": True,
        "js_runtimes": runtimes,
        "logger": DownloadLogger(),
        "cachedir": False,
        "quiet": True,
        "noprogress": True,
        "socket_timeout": 20,
        "retries": 2,
        "extractor_retries": 2,
        "fragment_retries": 2,
        "skip_unavailable_fragments": False,
    }
    url = f"https://www.youtube.com/watch?v={video_id}"
    try:
        with YoutubeDL(options) as client:
            info = client.extract_info(url, download=True)
    except DownloadError as exc:
        raise RuntimeError(download_error(str(exc))) from exc

    tracks = (info or {}).get("requested_downloads") or []
    if len(tracks) != 1 or not tracks[0].get("filepath"):
        raise RuntimeError("yt-dlp did not return a single video path")
    track = tracks[0]
    path = Path(track["filepath"]).resolve()
    if path.parent != directory.resolve() or not path.is_file() or not path.stat().st_size:
        raise RuntimeError("yt-dlp did not save a non-empty video in the temporary directory")
    fmt = track.get("format_id", info.get("format_id"))
    width = track.get("width", info.get("width"))
    height = track.get("height", info.get("height"))
    print(
        f"Downloaded {video_id}: format={fmt} {width}x{height} bytes={path.stat().st_size}",
        flush=True,
    )
    return path
