"""Download RealEstate10K videos and extract the requested PNG frames."""

import argparse
import json
import math
import shutil
import subprocess
import sys
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from frames import FrameSet
from video_source import download, youtube_id


def parse_args(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("split", choices=("test", "train"))
    parser.add_argument(
        "--data-root",
        type=Path,
        default=Path("RealEstate10K"),
        help="directory containing test/ and train/",
    )
    parser.add_argument(
        "--output-root",
        type=Path,
        default=Path("dataset"),
        help="output directory (default: dataset)",
    )
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--sequence", help="one sequence ID, without .txt")
    selection.add_argument("--limit", type=int, help="first N sequences in filename order")
    parser.add_argument("--video", type=Path, help="use a local video for --sequence")
    parser.add_argument("--ffmpeg", default="ffmpeg", help="FFmpeg executable name or path")
    args = parser.parse_args(argv)
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be positive")
    if args.video is not None:
        if not args.sequence:
            parser.error("--video requires --sequence")
        if not args.video.is_file():
            parser.error(f"Local video not found: {args.video}")
        args.video = args.video.resolve()
    if not shutil.which(args.ffmpeg):
        parser.error(f"FFmpeg not found: {args.ffmpeg}. Install it or pass --ffmpeg PATH")
    folder = args.data_root / args.split
    if not folder.is_dir():
        parser.error(f"Missing input folder: {folder}. Check --data-root and the extracted archive")
    if args.sequence is not None:
        if (
            not args.sequence
            or args.sequence in {".", ".."}
            or any(c in args.sequence for c in "/\\:")
        ):
            parser.error("--sequence must be a sequence ID, not a path")
        path = folder / f"{args.sequence}.txt"
        if not path.is_file():
            parser.error(f"Sequence not found: {path}")
        args.files = [path]
    else:
        args.files = sorted(folder.glob("*.txt"))[: args.limit]
        if not args.files:
            parser.error(f"No .txt sequences in {folder}")
    return args


def read_timestamps(path: Path, video_id: str) -> list[int]:
    timestamps = []
    with path.open(encoding="utf-8-sig") as stream:
        if youtube_id(stream.readline().strip()) != video_id:
            raise ValueError("Video URL changed after indexing")
        for number, line in enumerate(stream, 2):
            fields = line.split()
            if not fields:
                continue
            if len(fields) != 19 or not fields[0].isdecimal():
                raise ValueError(f"Line {number}: expected a non-negative timestamp and 18 numbers")
            try:
                finite = all(math.isfinite(float(x)) for x in fields[1:])
            except ValueError as exc:
                raise ValueError(f"Line {number}: invalid number") from exc
            if not finite:
                raise ValueError(f"Line {number}: non-finite camera parameter")
            timestamps.append(int(fields[0]))
    if not timestamps:
        raise ValueError("No frame timestamps")
    if len(timestamps) != len(set(timestamps)):
        raise ValueError("Duplicate frame timestamp")
    return timestamps


@dataclass
class Report:
    split: str
    succeeded: int = 0
    skipped: int = 0
    failed: int = 0

    def failure(self, sequence, video_id, stage, error, timestamp_us=None):
        self.failed += 1
        item = {
            "sequence": sequence,
            "video_id": video_id,
            "stage": stage,
            "timestamp_us": timestamp_us,
            "reason": str(error),
        }
        print(f"Failed: {json.dumps(item)}", file=sys.stderr)
        # Append immediately so even an interrupted run leaves a failure history.
        with open(f"failed_videos_{self.split}.txt", "a", encoding="utf-8") as file:
            print(sequence, file=file)
        with open(f"failed_videos_{self.split}.jsonl", "a", encoding="utf-8") as file:
            print(json.dumps(item), file=file)


def group_by_video(files, report):
    # Hold only paths in memory across the split, not millions of timestamps.
    groups = defaultdict(list)
    for path in files:
        try:
            if path.stem in {".", ".."}:
                raise ValueError("Invalid sequence ID")
            with path.open(encoding="utf-8-sig") as stream:
                video_id = youtube_id(stream.readline().strip())
        except (OSError, ValueError) as exc:
            report.failure(path.stem, None, "input", exc)
            continue
        groups[video_id].append(path)
    return groups


def process_group(args, video_id, paths, report):
    source = {"video_id": video_id}
    if args.video:
        stat = args.video.stat()
        source.update(local=str(args.video), bytes=stat.st_size, modified_ns=stat.st_mtime_ns)

    jobs = []
    for path in paths:
        sequence = path.stem
        frames = FrameSet(
            args.output_root / args.split / sequence,
            args.output_root / ".realestate10k" / args.split / f"{sequence}.json",
            source,
        )
        try:
            timestamps = read_timestamps(path, video_id)
        except (OSError, ValueError) as exc:
            report.failure(sequence, video_id, "input", exc)
            continue
        try:
            pending = frames.pending(timestamps)
        except (OSError, ValueError) as exc:
            report.failure(sequence, video_id, "validation", exc)
            continue
        if pending:
            jobs.append((frames, pending))
        else:
            report.skipped += 1
    if not jobs:
        return

    with TemporaryDirectory(prefix="re10k-") as temp:
        try:
            video = args.video or download(video_id, Path(temp))
        except (OSError, RuntimeError, ValueError) as exc:
            for frames, _ in jobs:
                report.failure(frames.directory.name, video_id, "download", exc)
            return

        for frames, pending in jobs:
            sequence = frames.directory.name
            print(f"Extracting {sequence}: {len(pending)} frames", flush=True)
            for timestamp in pending:
                try:
                    frames.write(args.ffmpeg, video, timestamp)
                except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as exc:
                    report.failure(sequence, video_id, "extract", exc, timestamp)
                    break
            else:
                report.succeeded += 1


def main(argv=None):
    args = parse_args(argv)
    report = Report(args.split)
    try:
        groups = group_by_video(args.files, report)
        print(f"Selected {len(args.files)} sequences from {len(groups)} videos", flush=True)
        for video_id, paths in groups.items():
            process_group(args, video_id, paths, report)
    except KeyboardInterrupt:
        print("Interrupted. Rerun the same command to resume.", file=sys.stderr)
        return 130
    except OSError as exc:
        print(f"Cannot continue: {exc}", file=sys.stderr)
        return 1
    print(f"Summary: succeeded={report.succeeded} skipped={report.skipped} failed={report.failed}")
    return 1 if report.failed else 0


if __name__ == "__main__":
    sys.exit(main())
