"""Validate and atomically publish RealEstate10K PNGs."""

import json
import subprocess
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path

from PIL import Image


@contextmanager
def staged_file(destination: Path):
    """Write on the destination filesystem so a completed replacement is atomic."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=destination.parent, suffix=".tmp", delete=False) as tmp:
        temporary = Path(tmp.name)
    try:
        yield temporary
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)


def png_size(path: Path) -> tuple[int, int] | None:
    try:
        with Image.open(path, formats=["PNG"]) as image:
            image.verify()  # Check chunk CRCs, then reopen to check actual decoding.
        with Image.open(path, formats=["PNG"]) as image:
            image.load()
            return image.size
    except (OSError, SyntaxError, ValueError, Image.DecompressionBombError):
        return None


def extract(ffmpeg: str, video: Path, timestamp_us: int) -> Image.Image:
    # Preserve the original millisecond seek convention. A dataset timestamp
    # can be a few microseconds later than the corresponding presentation time.
    seek = f"{timestamp_us // 1000}ms"
    command = [
        ffmpeg,
        "-nostdin",
        "-v",
        "error",
        "-ss",
        seek,
        "-i",
        str(video),
        "-map",
        "0:v:0",
        "-frames:v",
        "1",
        "-f",
        "image2pipe",
        "-vcodec",
        "png",
        "pipe:1",
    ]
    result = subprocess.run(command, check=False, capture_output=True, timeout=120)
    if result.returncode or not result.stdout:
        detail = result.stderr.decode(errors="replace").strip()[-500:]
        raise RuntimeError(
            f"FFmpeg exit {result.returncode}: {detail or 'no frame at this timestamp'}"
        )
    with Image.open(BytesIO(result.stdout), formats=["PNG"]) as frame:
        frame.load()
        if frame.width >= 1000:
            return frame.resize((frame.width // 2, frame.height // 2), Image.Resampling.BILINEAR)
        return frame.copy()


@dataclass
class FrameSet:
    directory: Path
    state: Path
    source: dict
    size: tuple[int, int] | None = None

    def pending(self, timestamps: list[int]) -> list[int]:
        """Inspect images before acquiring a video. Never trust directory existence."""
        if self.state.is_file():
            saved = json.loads(self.state.read_text(encoding="utf-8"))
            if not isinstance(saved, dict) or saved.get("source") != self.source:
                raise ValueError(
                    "Source changed. Use a separate --output-root to avoid mixing videos"
                )
            size = saved.get("size")
            if not (
                isinstance(size, list)
                and len(size) == 2
                and all(type(n) is int and n > 0 for n in size)
            ):
                raise ValueError(f"Invalid image size in {self.state}")
            self.size = tuple(size)

        if not self.directory.exists():
            return timestamps
        expected = {f"{t}.png" for t in timestamps}
        for file in self.directory.iterdir():
            if file.suffix.lower() == ".png" and file.name not in expected:
                raise ValueError(
                    f"Unexpected image {file.name}. Check the metadata or use another --output-root"
                )
        # Establish dimensions from the video before reusing any legacy outputs.
        if self.size is None:
            return timestamps
        return [t for t in timestamps if png_size(self.directory / f"{t}.png") != self.size]

    def record_size(self, size: tuple[int, int]) -> None:
        with staged_file(self.state) as tmp:
            tmp.write_text(json.dumps({"source": self.source, "size": size}), encoding="utf-8")
        self.size = size

    def write(self, ffmpeg: str, video: Path, timestamp_us: int) -> None:
        output = self.directory / f"{timestamp_us}.png"
        if self.size is not None and png_size(output) == self.size:
            return  # A legacy directory may contain reusable frames.
        with extract(ffmpeg, video, timestamp_us) as image:
            if self.size is None:
                self.record_size(image.size)
                if png_size(output) == self.size:
                    return
            if image.size != self.size:
                raise ValueError(
                    f"Image size changed from {self.size} to {image.size}. Use a separate --output-root"
                )
            with staged_file(output) as tmp:
                image.save(tmp, format="PNG")
                if png_size(tmp) != self.size:
                    raise ValueError("Saved frame failed PNG validation")
