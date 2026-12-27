"""Download RealEstate10K frames with yt-dlp, FFmpeg and Pillow."""

import argparse
import json
import math
import re
import shutil
import subprocess
import sys
from collections import Counter, defaultdict
from contextlib import contextmanager
from io import BytesIO
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory
from urllib.parse import parse_qs, urlsplit

from PIL import Image
from yt_dlp import YoutubeDL
from yt_dlp.utils import DownloadError


def get_video_id(url):
    parts = urlsplit(url)
    video_id = ""
    if parts.hostname in {"youtube.com", "www.youtube.com", "m.youtube.com"} and parts.path == "/watch":
        video_id = parse_qs(parts.query).get("v", [""])[0]
    elif parts.hostname == "youtu.be":
        video_id = parts.path.lstrip("/")
    if parts.scheme not in {"http", "https"} or not re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id):
        raise ValueError("Expected a YouTube video URL")
    return video_id


def read_timestamps(path, video_id):
    with path.open(encoding="utf-8-sig") as file:
        if get_video_id(file.readline().strip()) != video_id:
            raise ValueError("Video URL changed")
        timestamps = []
        for number, line in enumerate(file, 2):
            fields = line.split()
            if not fields:
                continue
            if len(fields) != 19 or not fields[0].isdecimal():
                raise ValueError(f"Line {number}: invalid timestamp or camera parameters")
            if not all(math.isfinite(float(value)) for value in fields[1:]):
                raise ValueError(f"Line {number}: non-finite camera parameter")
            timestamps.append(int(fields[0]))
    if not timestamps or len(set(timestamps)) != len(timestamps):
        raise ValueError("Missing or duplicate timestamps")
    return timestamps


def download(video_id, folder):
    runtimes = {name: {} for name in ("deno", "node") if shutil.which(name)}
    if not runtimes:
        raise RuntimeError("Install Node.js or Deno and add it to PATH")
    with YoutubeDL({
        "format": "bestvideo[protocol=https]/bestvideo",
        "paths": {"home": str(folder)},
        "outtmpl": "source.%(ext)s",
        "js_runtimes": runtimes,
        "noplaylist": True,
        "cachedir": False,
        "quiet": True,
        "noprogress": True,
        "socket_timeout": 20,
        "retries": 2,
        "extractor_retries": 2,
        "fragment_retries": 2,
        "skip_unavailable_fragments": False,
    }) as downloader:
        info = downloader.extract_info(f"https://www.youtube.com/watch?v={video_id}")
    tracks = (info or {}).get("requested_downloads", [])
    if len(tracks) != 1 or not tracks[0].get("filepath"):
        raise RuntimeError("Missing downloaded video path")
    video = Path(tracks[0]["filepath"]).resolve()
    if video.parent != folder.resolve() or not video.is_file() or not video.stat().st_size:
        raise RuntimeError("Video download is incomplete")
    print(f"Downloaded {video_id}: format={info.get('format_id')} "
          f"{info.get('width')}x{info.get('height')} bytes={video.stat().st_size}", flush=True)
    return video


def png_size(path):
    try:
        with Image.open(path, formats=["PNG"]) as image:
            image.verify()
        with Image.open(path, formats=["PNG"]) as image:
            image.load()
            return image.size
    except (OSError, SyntaxError, ValueError, Image.DecompressionBombError):
        return None


@contextmanager
def staged_file(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, suffix=".tmp", delete=False) as file:
        temp = Path(file.name)
    try:
        yield temp
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def extract_frame(video, timestamp, ffmpeg):
    # Preserve the original millisecond seek and microsecond filenames.
    result = subprocess.run([
        ffmpeg, "-nostdin", "-v", "error", "-ss", f"{timestamp // 1000}ms",
        "-i", str(video), "-map", "0:v:0", "-frames:v", "1",
        "-f", "image2pipe", "-vcodec", "png", "pipe:1",
    ], capture_output=True, timeout=120, check=False)
    if result.returncode or not result.stdout:
        raise RuntimeError(result.stderr.decode(errors="replace").strip() or "No frame at this timestamp")
    with Image.open(BytesIO(result.stdout), formats=["PNG"]) as image:
        image.load()
        if image.width >= 1000:
            return image.resize((image.width // 2, image.height // 2), Image.Resampling.BILINEAR)
        return image.copy()


def pending_frames(directory, state, source, timestamps):
    size = None
    if state.is_file():
        saved = json.loads(state.read_text(encoding="utf-8"))
        if not isinstance(saved, dict) or saved.get("source") != source:
            raise ValueError("Source changed. Use another --output-root")
        dimensions = saved.get("size")
        if not (isinstance(dimensions, list) and len(dimensions) == 2
                and all(type(value) is int and value > 0 for value in dimensions)):
            raise ValueError(f"Invalid image size in {state}")
        size = tuple(dimensions)

    expected = {f"{timestamp}.png" for timestamp in timestamps}
    if directory.exists() and any(
        path.suffix.lower() == ".png" and path.name not in expected for path in directory.iterdir()
    ):
        raise ValueError("Unexpected image. Check the metadata or use another --output-root")
    pending = [timestamp for timestamp in timestamps
               if size is None or png_size(directory / f"{timestamp}.png") != size]
    return size, pending


def log_failure(split, counts, sequence, video_id, stage, error, timestamp=None):
    counts["failed"] += 1
    item = {"sequence": sequence, "video_id": video_id, "stage": stage,
            "timestamp_us": timestamp, "reason": re.sub(r"https?://\S+", "<url>", str(error))}
    print(f"Failed: {json.dumps(item)}", file=sys.stderr)
    with open(f"failed_videos_{split}.txt", "a", encoding="utf-8") as file:
        print(sequence, file=file)
    with open(f"failed_videos_{split}.jsonl", "a", encoding="utf-8") as file:
        print(json.dumps(item), file=file)


def process_video(args, video_id, paths, counts):
    source = {"video_id": video_id}
    if args.video:
        stat = args.video.stat()
        source.update(local=str(args.video), bytes=stat.st_size, modified_ns=stat.st_mtime_ns)

    with TemporaryDirectory(prefix="re10k-") as folder:
        video = args.video
        download_failure = None
        for path in paths:
            sequence = path.stem
            directory = args.output_root / args.split / sequence
            state = args.output_root / ".realestate10k" / args.split / f"{sequence}.json"
            stage, timestamp = "input", None
            try:
                timestamps = read_timestamps(path, video_id)
                stage = "validation"
                size, pending = pending_frames(directory, state, source, timestamps)
                if not pending:
                    counts["skipped"] += 1
                    continue

                stage = "download"
                if download_failure:
                    raise download_failure
                if video is None:
                    try:
                        video = download(video_id, Path(folder))
                    except (DownloadError, OSError, RuntimeError, ValueError) as error:
                        download_failure = error
                        raise

                stage = "extract"
                print(f"Extracting {sequence}: {len(pending)} frames", flush=True)
                for timestamp in pending:
                    output = directory / f"{timestamp}.png"
                    if size is not None and png_size(output) == size:
                        continue
                    with extract_frame(video, timestamp, args.ffmpeg) as image:
                        if size is None:
                            size = image.size
                            with staged_file(state) as temp:
                                temp.write_text(json.dumps({"source": source, "size": size}), encoding="utf-8")
                            if png_size(output) == size:
                                continue
                        if image.size != size:
                            raise ValueError("Frame dimensions changed. Use another --output-root")
                        with staged_file(output) as temp:
                            image.save(temp, format="PNG")
                            if png_size(temp) != size:
                                raise ValueError("Saved PNG is invalid")
                counts["succeeded"] += 1
            except (DownloadError, OSError, ValueError, RuntimeError, subprocess.TimeoutExpired,
                    Image.DecompressionBombError, SyntaxError) as error:
                log_failure(args.split, counts, sequence, video_id, stage, error, timestamp)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("split", choices=("test", "train"))
    parser.add_argument("--data-root", type=Path, default=Path("RealEstate10K"))
    parser.add_argument("--output-root", type=Path, default=Path("dataset"))
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--sequence", help="sequence ID without .txt")
    selection.add_argument("--limit", type=int, help="first N sequences")
    parser.add_argument("--video", type=Path, help="local video for --sequence")
    parser.add_argument("--ffmpeg", default="ffmpeg")
    args = parser.parse_args(argv)
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be positive")
    if args.video is not None:
        if not args.sequence or not args.video.is_file():
            parser.error("--video requires --sequence and an existing local video")
        args.video = args.video.resolve()
    if not shutil.which(args.ffmpeg):
        parser.error("FFmpeg not found. Install it or pass --ffmpeg PATH")

    folder = args.data_root / args.split
    files = sorted(path for path in folder.glob("*.txt")
                   if args.sequence is None or path.stem == args.sequence)[:args.limit]
    if not files:
        parser.error(f"No matching .txt sequences in {folder}")

    counts = Counter()
    groups = defaultdict(list)
    for path in files:
        try:
            if path.stem in {".", ".."}:
                raise ValueError("Invalid sequence ID")
            with path.open(encoding="utf-8-sig") as file:
                video_id = get_video_id(file.readline().strip())
            groups[video_id].append(path)
        except (OSError, ValueError) as error:
            log_failure(args.split, counts, path.stem, None, "input", error)

    print(f"Selected {len(files)} sequences from {len(groups)} videos", flush=True)
    try:
        for video_id, paths in groups.items():
            process_video(args, video_id, paths, counts)
    except KeyboardInterrupt:
        print("Interrupted. Rerun the same command to resume.", file=sys.stderr)
        return 130
    except OSError as error:
        print(f"Cannot continue: {error}", file=sys.stderr)
        return 1
    print("Summary: " + " ".join(f"{key}={counts[key]}" for key in ("succeeded", "skipped", "failed")))
    return int(counts["failed"] > 0)


if __name__ == "__main__":
    sys.exit(main())
