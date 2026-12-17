"""Video probing tests. Files are generated inside the project's tmp folder."""
from datetime import datetime
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from video import FFMPEG, _WINDOW, _capture_date, probe_video


class TestVideo(unittest.TestCase):
    def setUp(self):
        base = Path(__file__).resolve().parent / "tmp"
        base.mkdir(exist_ok=True)
        self.work = TemporaryDirectory(dir=base)
        self.addCleanup(self.work.cleanup)
        self.root = Path(self.work.name)

    def generate(self, *args):
        subprocess.run(
            [str(FFMPEG), "-nostdin", "-v", "error", *map(str, args)],
            stdin=subprocess.DEVNULL, creationflags=_WINDOW, timeout=15, check=True,
        )

    def test_mp4(self):
        path = self.root / "视频 (1) & 2.mp4"
        stamp = "2020-04-05T13:14:15Z"
        self.generate("-f", "lavfi", "-i", "color=c=red:s=960x540:d=1.2",
                      "-metadata", "creation_time=" + stamp, "-c:v", "mpeg4", path)
        initial = path.read_bytes()
        frame, duration, width, height, taken = probe_video(path)
        self.assertEqual((width, height), (960, 540))
        self.assertAlmostEqual(duration, 1.2, places=2)
        self.assertEqual(taken, datetime.fromisoformat(stamp).astimezone().strftime("%Y-%m-%d %H:%M:%S"))
        self.assertEqual(frame.mode, "RGB")
        self.assertEqual(frame.size, (768, 432))
        self.assertGreater(frame.getpixel((20, 20))[0], 240)
        self.assertEqual(path.read_bytes(), initial)

    def test_rotation(self):
        path, rotated = self.root / "video.mp4", self.root / "rotated.mov"
        self.generate("-f", "lavfi", "-i", "color=c=blue:s=320x180:d=0.2",
                      "-c:v", "mpeg4", path)
        self.generate("-display_rotation", "90", "-i", path, "-c", "copy", rotated)
        frame, duration, width, height, _ = probe_video(rotated)
        self.assertEqual((width, height), (180, 320))
        self.assertEqual(frame.size, (180, 320))
        self.assertGreater(duration, 0)

    def test_apple_local_date(self):
        log = ("    creation_time : 2018-01-02T03:04:05Z\n"
               "    com.apple.quicktime.creationdate: 2018-01-02T11:04:05+0800\n")
        self.assertEqual(_capture_date(log), "2018-01-02 11:04:05")
        self.assertIsNone(_capture_date("    creation_time : invalid\n"))

    def test_unsupported_or_missing(self):
        path = self.root / "file.mp4"
        empty = (None, 0.0, 0, 0, None)
        self.assertEqual(probe_video(path), empty)
        path.write_bytes(b"broken video")
        self.assertEqual(probe_video(path), empty)
        valid = self.root / "other.mp4"
        self.generate("-f", "lavfi", "-i", "color=c=blue:s=64x64:d=0.1",
                      "-c:v", "mpeg4", valid)
        path.write_bytes(b"ffconcat version 1.0\nfile other.mp4\n")
        self.assertEqual(probe_video(path), empty)
        with patch("video.subprocess.run", side_effect=subprocess.TimeoutExpired("ffmpeg", 15)):
            self.assertEqual(probe_video(valid), empty)


if __name__ == "__main__":
    unittest.main()
