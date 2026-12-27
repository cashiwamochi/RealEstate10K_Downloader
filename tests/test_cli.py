"""Exercise the public CLI with a local, lossless four-frame video."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image

SCRIPT = Path(__file__).resolve().parents[1] / "generate_dataset.py"
SEQUENCE = "0123456789abcdef"
VIDEO_ID = "0123456789A"
FRAMES = {
    0: (255, 0, 0),
    250_000: (0, 255, 0),
    500_000: (0, 0, 255),
    750_000: (255, 255, 0),
}


class DatasetCLI(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="dataset cli ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.video = self.root / "source video.mkv"
        self.frames = self.root / "dataset" / "test" / SEQUENCE
        self.local = ("--sequence", SEQUENCE, "--video", self.video)

    def metadata(self, timestamps=FRAMES, split="test", data_root="RealEstate10K"):
        folder = self.root / data_root / split
        folder.mkdir(parents=True, exist_ok=True)
        pose = "0.8 0.8 0.5 0.5 0 0 1 0 0 0 0 1 0 0 0 0 1 0"
        (folder / f"{SEQUENCE}.txt").write_text(
            f"https://www.youtube.com/watch?v={VIDEO_ID}\n"
            + "".join(f"{t} {pose}\n" for t in timestamps),
            encoding="utf-8",
        )

    def make_video(self, width=1000):
        subprocess.run(
            [
                "ffmpeg",
                "-loglevel",
                "error",
                "-f",
                "rawvideo",
                "-pix_fmt",
                "rgb24",
                "-s",
                f"{width}x64",
                "-r",
                "4",
                "-i",
                "pipe:0",
                "-c:v",
                "ffv1",
                "-pix_fmt",
                "bgr0",
                self.video,
            ],
            input=b"".join(bytes(rgb) * (width * 64) for rgb in FRAMES.values()),
            check=True,
            timeout=30,
        )

    def cli(self, *args, success=True):
        result = subprocess.run(
            [sys.executable, SCRIPT, *args],
            cwd=self.root,
            timeout=60,
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
        )
        self.assertEqual(result.returncode == 0, success, result.stdout)
        return result.stdout

    def check_frames(self, folder, size):
        self.assertEqual({p.name for p in folder.glob("*.png")}, {f"{t}.png" for t in FRAMES})
        for t, rgb in FRAMES.items():
            with Image.open(folder / f"{t}.png") as image:
                self.assertEqual(image.format, "PNG")
                self.assertEqual(image.size, size)
                self.assertEqual(image.convert("RGB").getpixel((0, 0)), rgb, f"at {t} us")

    def test_train_with_custom_paths_and_no_downscaling_below_threshold(self):
        self.metadata(split="train", data_root="input poses")
        self.make_video(width=998)
        self.cli("train", *self.local, "--data-root", "input poses", "--output-root", "out dir")
        self.check_frames(self.root / "out dir" / "train" / SEQUENCE, (998, 64))

    def test_resize_at_threshold_repair_incomplete_sequence_and_skip_complete(self):
        self.metadata()
        self.make_video()
        summary = "Summary: succeeded=1 skipped=0 failed=0"
        self.assertIn(summary, self.cli("test", *self.local))
        self.check_frames(self.frames, (500, 32))

        good, missing, broken, wrong_size = [self.frames / f"{t}.png" for t in FRAMES]
        original_time = good.stat().st_mtime_ns
        missing.unlink()
        broken.write_bytes(b"not a PNG")
        Image.new("RGB", (42, 32)).save(wrong_size)
        self.assertIn(summary, self.cli("test", *self.local))
        self.check_frames(self.frames, (500, 32))
        self.assertEqual(good.stat().st_mtime_ns, original_time)

        mtimes = {p: p.stat().st_mtime_ns for p in self.frames.glob("*.png")}
        self.assertIn("Summary: succeeded=0 skipped=1 failed=0", self.cli("test", *self.local))
        self.assertEqual({p: p.stat().st_mtime_ns for p in mtimes}, mtimes)
        self.assertTrue(self.video.is_file())

    def test_timestamp_past_end_is_logged_even_if_ffmpeg_exits_zero(self):
        self.metadata([0, 9_000_000])
        self.make_video()
        output = self.cli("test", *self.local, success=False)
        self.assertIn("Summary: succeeded=0 skipped=0 failed=1", output)
        self.assertFalse((self.frames / "9000000.png").exists())
        names = (self.root / "failed_videos_test.txt").read_text(encoding="utf-8")
        self.assertEqual(names.splitlines(), [SEQUENCE])
        error = json.loads((self.root / "failed_videos_test.jsonl").read_text(encoding="utf-8"))
        self.assertEqual(error["sequence"], SEQUENCE)
        self.assertEqual(error["video_id"], VIDEO_ID)
        self.assertEqual(error["timestamp_us"], 9_000_000)
        self.assertTrue(error["stage"])
        self.assertTrue(error["reason"])

    def test_verify_legacy_dimensions_and_preserve_unexpected_files(self):
        self.metadata([0])
        self.make_video()
        self.frames.mkdir(parents=True)
        target = self.frames / "0.png"
        Image.new("RGB", (42, 32)).save(target)
        self.cli("test", *self.local)
        with Image.open(target) as img:
            self.assertEqual(img.size, (500, 32))
        extra = self.frames / "500000.png"
        extra.write_bytes(target.read_bytes())
        self.assertIn("Unexpected image", self.cli("test", *self.local, success=False))
        self.assertTrue(extra.is_file())

    def test_invalid_video_is_a_failure(self):
        self.metadata([0])
        self.video.write_bytes(b"invalid video")
        output = self.cli("test", *self.local, success=False)
        self.assertIn("Summary: succeeded=0 skipped=0 failed=1", output)
        self.assertFalse((self.frames / "0.png").exists())

    def test_empty_split_is_rejected(self):
        (self.root / "RealEstate10K" / "test").mkdir(parents=True)
        self.assertIn("test", self.cli("test", success=False).lower())

    def test_missing_ffmpeg_is_rejected(self):
        self.metadata()
        self.make_video()
        output = self.cli("test", *self.local, "--ffmpeg", "nonexistent-ffmpeg", success=False)
        self.assertIn("ffmpeg", output.lower())

    def test_local_video_requires_sequence(self):
        self.metadata()
        self.make_video()
        output = self.cli("test", "--video", self.video, success=False)
        self.assertIn("--sequence", output)
