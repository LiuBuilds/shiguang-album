import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

from PIL import Image
from PySide6.QtCore import Qt

from catalog import Catalog
from covers import CoverWorker
from video import FFMPEG, _WINDOW


class CoverTests(unittest.TestCase):
    def setUp(self):
        tmp = Path(__file__).resolve().parent / "tmp"
        tmp.mkdir(exist_ok=True)
        folder = TemporaryDirectory(dir=tmp)
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.media = self.root / "source"
        self.media.mkdir()
        self.data = self.root / "index"
        self.catalog = Catalog(self.data)

    def index(self):
        self.catalog.scan(self.media, lambda _: ("人物肖像", 0.1, b""),
                          lambda *_: None, lambda: False)
        return self.catalog.items()

    def worker(self, rows):
        worker = CoverWorker(self.data, rows)
        updates, progress = [], []
        worker.updated.connect(updates.append, Qt.ConnectionType.DirectConnection)
        worker.progress.connect(lambda *args: progress.append(args), Qt.ConnectionType.DirectConnection)
        self.addCleanup(worker.wait, 2000)
        self.addCleanup(worker.stop)
        return worker, updates, progress

    def test_first_frame_and_cache_only(self):
        path = self.media / "测试.mp4"
        subprocess.run([
            str(FFMPEG), "-nostdin", "-loglevel", "error", "-f", "lavfi", "-i",
            "color=c=red:s=960x540:d=0.5", "-c:v", "mpeg4", str(path),
        ], creationflags=_WINDOW, stdin=subprocess.DEVNULL, timeout=10, check=True)
        Image.new("RGB", (36, 24)).save(self.media / "photo.jpg")
        original = path.read_bytes()
        rows = self.index()
        movie = next(row for row in rows if row["kind"] == "video")
        worker, updates, progress = self.worker(rows)
        with patch("video._metadata", side_effect=AssertionError("unexpected metadata parsing")):
            worker.start()
            self.assertTrue(worker.wait(12000))
        self.assertEqual(progress[-1], (1, 1, 0))
        self.assertEqual(updates, [movie["thumb"]])
        with Image.open(movie["thumb"]) as frame:
            self.assertEqual(frame.size, (512, 288))
            self.assertGreater(frame.getpixel((0, 0))[0], 240)
        self.assertEqual(rows, self.catalog.items())
        self.assertEqual(path.read_bytes(), original)
        worker, updates, progress = self.worker(rows)
        with patch("covers.probe_video") as decoder:
            worker.start()
            self.assertTrue(worker.wait(2000))
            decoder.assert_not_called()
        self.assertEqual(progress, [(0, 0, 0)])

    def test_stale_and_missing(self):
        paths = [self.media / f"{i}.mp4" for i in range(3)]
        for path in paths:
            path.write_bytes(b"video")
        rows = self.index()
        stamp = paths[0].stat().st_mtime_ns + 5_000_000_000
        os.utime(paths[0], ns=(stamp, stamp))
        paths[1].write_bytes(b"replaced")
        paths[2].unlink()
        worker, updates, progress = self.worker(rows)
        with patch("covers.probe_video") as decoder:
            worker.start()
            self.assertTrue(worker.wait(2000))
            decoder.assert_not_called()
        self.assertEqual(progress[-1], (3, 3, 3))
        self.assertEqual(updates, [])

    def test_priority_pause_stop(self):
        for i in range(3):
            (self.media / f"{i}.mp4").write_bytes(b"video")
        rows = self.index()
        worker, updates, progress = self.worker(rows)
        started = Event()
        paths = []

        def blocking_probe(path, *, cover_only):
            paths.append(str(path))
            started.set()
            cover_only.wait(2)
            return None, 0, 0, 0, None

        with patch("covers.probe_video", side_effect=blocking_probe):
            worker.pause()
            worker.start()
            self.assertFalse(started.wait(0.05))
            worker.prioritize([rows[-1]["path"]])
            worker.resume()
            self.assertTrue(started.wait(1))
            worker.pause()
            worker.stop()
            self.assertTrue(worker.wait(1000))
        self.assertEqual(paths, [rows[-1]["path"]])
        self.assertEqual(updates, [])
        self.assertEqual(progress[-1], (0, 3, 0))


if __name__ == "__main__":
    unittest.main()
