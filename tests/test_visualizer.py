import tempfile
import unittest
from pathlib import Path

import vizualizer


@unittest.skipIf(vizualizer.IMPORT_ERROR is not None, "Viewer dependencies missing")
class VisualizerTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "poses.txt"

    def write_poses(self, rows):
        self.path.write_text("https://example.com/video\n" + rows, encoding="utf-8")

    def test_poses_relative_to_first_camera(self):
        import numpy as np

        self.write_poses(
            "\n 0  1 1 0 0 0 0\t0 -1 0 3  1 0 0 4  0 0 1 5\n"
            "1000 1 1 0 0 0 0 1 0 0 2 0 1 0 1 0 0 1 3\n"
        )
        first, second = vizualizer.read_poses(self.path)
        np.testing.assert_allclose(first, np.eye(4), atol=1e-12)
        np.testing.assert_allclose(
            second, [[0, -1, 0, 4], [1, 0, 0, 2], [0, 0, 1, 2], [0, 0, 0, 1]]
        )

    def test_invalid_input_reports_line(self):
        for row in ("1 2", "1 " + "0 " * 18, "1 nan " + "0 " * 17):
            with self.subTest(row=row):
                self.write_poses("\n" + row)
                with self.assertRaisesRegex(ValueError, "line 3"):
                    vizualizer.read_poses(self.path)

    def test_empty_trajectory(self):
        self.write_poses("\n")
        with self.assertRaisesRegex(ValueError, "no camera poses"):
            vizualizer.read_poses(self.path)
