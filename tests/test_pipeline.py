"""Offline tests for download grouping, failures and restart behavior."""

import json
import tempfile
import unittest
from contextlib import chdir, redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from PIL import Image

import generate_dataset
from video_source import download, download_error

VIDEO = "abcdefghijk"
OTHER = "0123456789A"


class PipelineTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.enterContext(chdir(temp.name))
        self.folder = Path("RealEstate10K/test")
        self.folder.mkdir(parents=True)
        self.download = self.enterContext(patch("generate_dataset.download"))
        self.download.return_value = Path("source")
        self.extract = self.enterContext(patch("frames.extract"))
        self.extract.side_effect = lambda *_: Image.new("RGB", (8, 6), "blue")

    def sequence(self, name, video=VIDEO, timestamps=(0, 250000)):
        rows = [f"{t}" + " 0" * 18 for t in timestamps]
        (self.folder / f"{name}.txt").write_text(
            f"https://www.youtube.com/watch?v={video}\n" + "\n".join(rows),
            encoding="utf-8",
        )

    def cli(self, *args, expected=0):
        output = StringIO()
        with redirect_stdout(output), redirect_stderr(output):
            result = generate_dataset.main(["test", *args])
        self.assertEqual(result, expected, output.getvalue())
        return output.getvalue()

    def errors(self):
        lines = Path("failed_videos_test.jsonl").read_text(encoding="utf-8").splitlines()
        return [json.loads(line) for line in lines]

    def test_shared_video_and_skip_before_network(self):
        self.sequence("a")
        self.sequence("b")
        self.sequence("c", OTHER)
        self.assertIn("succeeded=2", self.cli("--limit", "2"))
        self.download.assert_called_once()
        self.assertFalse(Path("dataset/test/c").exists())
        self.assertFalse(self.download.call_args.args[1].exists())
        self.download.reset_mock()
        self.assertIn("skipped=2", self.cli("--limit", "2"))
        self.download.assert_not_called()

    def test_all_failed_then_retry(self):
        self.sequence("a")
        self.sequence("b")
        self.download.side_effect = RuntimeError("access denied")
        self.assertIn("succeeded=0 skipped=0 failed=2", self.cli(expected=1))
        self.assertEqual([e["sequence"] for e in self.errors()], ["a", "b"])
        self.assertEqual({e["stage"] for e in self.errors()}, {"download"})
        self.extract.assert_not_called()
        self.download.side_effect = None
        self.assertIn("succeeded=2", self.cli())

    def test_partial_failure_does_not_stop_next_video(self):
        self.sequence("a")
        self.sequence("b", OTHER)
        self.download.side_effect = [RuntimeError("private video"), Path("other")]
        self.assertIn("succeeded=1 skipped=0 failed=1", self.cli(expected=1))
        self.assertEqual(self.errors()[0]["video_id"], VIDEO)
        self.assertTrue(Path("dataset/test/b/0.png").is_file())

    def test_interrupted_write_leaves_no_partial_png_and_resumes(self):
        self.sequence("a")
        self.extract.side_effect = [Image.new("RGB", (8, 6)), KeyboardInterrupt()]
        self.cli(expected=130)
        self.assertTrue(Path("dataset/test/a/0.png").exists())
        self.assertFalse(Path("dataset/test/a/250000.png").exists())
        self.assertFalse(self.download.call_args.args[1].exists())
        self.extract.reset_mock()
        self.extract.side_effect = [Image.new("RGB", (8, 6))]
        self.cli()
        self.extract.assert_called_once()
        self.assertEqual(self.extract.call_args.args[2], 250000)

    def test_write_error_does_not_publish_incomplete_file(self):
        self.sequence("a")
        with patch.object(Image.Image, "save", side_effect=OSError("disk full")):
            self.cli(expected=1)
        self.assertEqual(self.errors()[0]["timestamp_us"], 0)
        self.assertFalse(list(Path("dataset/test/a").iterdir()))
        self.cli()

    def test_bad_inputs_are_rejected_before_download(self):
        self.sequence("empty", timestamps=())
        self.sequence("duplicate", timestamps=(0, 0))
        self.sequence("negative", timestamps=(-1,))
        self.sequence("invalid", timestamps=("xyz",))
        (self.folder / "bad.txt").write_text("https://example.org/\n0", encoding="utf-8")
        self.assertIn("failed=5", self.cli(expected=1))
        self.assertEqual({e["stage"] for e in self.errors()}, {"input"})
        self.download.assert_not_called()

    def test_changed_source_is_not_mixed_with_good_frames(self):
        self.sequence("a")
        self.cli()
        self.sequence("a", OTHER)
        self.cli(expected=1)
        self.assertEqual(self.errors()[0]["stage"], "validation")
        self.download.assert_called_once()


class DownloaderTests(unittest.TestCase):
    @patch("video_source.shutil.which", return_value="node")
    @patch("yt_dlp.YoutubeDL")
    def test_uses_actual_path_and_rejects_empty_download(self, client, _which):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            output = folder / "video without extension"
            extract = client.return_value.__enter__.return_value.extract_info
            extract.return_value = {
                "requested_downloads": [{"filepath": str(output)}],
                "format_id": "136",
                "width": 1280,
                "height": 720,
            }
            output.write_bytes(b"mock media")
            self.assertEqual(download(VIDEO, folder), output.resolve())
            self.assertIn("bestvideo", client.call_args.args[0]["format"])
            output.write_bytes(b"")
            with self.assertRaisesRegex(RuntimeError, "non-empty"):
                download(VIDEO, folder)

    def test_diagnostics_do_not_include_signed_urls(self):
        message = download_error("HTTP 403 forbidden https://example.org/?secret=xyz")
        self.assertIn("access denied", message)
        self.assertNotIn("secret", message)
