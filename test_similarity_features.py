"""Synthetic, isolated tests of similarity feature reuse. No personal photos."""
from contextlib import closing
from hashlib import sha256
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image, ImageDraw

import similar
import similarity_features as cache


class FeatureCacheTest(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory(dir=Path(__file__).resolve().parent / "tmp")
        self.addCleanup(work.cleanup)
        self.folder = Path(work.name)
        self.db = self.folder / cache._FILENAME
        image = Image.new("RGB", (180, 112), "#172945")
        draw = ImageDraw.Draw(image)
        draw.ellipse((14, 20, 68, 74), fill="#dc7351")
        draw.rectangle((98, 52, 132, 83), fill="#d6c77e")
        self.rows = [self.add(i, image, q) for i, q in enumerate((93, 91, 93), 1)]
        self.rows.append(self.add(4, Image.new("RGB", (24, 24), "pink")))

    def add(self, pk, image, quality=90):
        path = self.folder / f"thumbnail_{pk}.jpg"
        image.save(path, quality=quality)
        vec = np.zeros(512, dtype="<f4")
        vec[0] = 1
        return dict(id=pk, kind="photo", path=str(self.folder / f"dummy_{pk}.jpg"),
                    width=4000, height=2600, thumb=str(path), taken_source="exif",
                    sha256=sha256(path.read_bytes()).hexdigest(), vector=vec.tobytes(),
                    taken=f"2024-02-01 00:00:0{pk%10}")

    def match(self, folder, progress=lambda *_: None, cancelled=lambda:False):
        return similar.find_groups(self.rows, progress, cancelled, cache_dir=folder)

    def test_equivalent_groups_and_rebind_current_rows(self):
        expected = self.match(None)
        self.assertEqual(len(expected[0]["items"]), 3)
        self.assertFalse(self.db.exists())
        with patch.object(similar, "_features", wraps=similar._features) as extract:
            self.assertEqual(self.match(self.folder), expected)
            self.assertEqual(extract.call_count, 3)
        raw = self.db.read_bytes()
        self.assertNotIn(b"thumbnail_", raw)
        self.assertNotIn(b"dummy_", raw)
        self.assertNotIn(b"2024-02-01", raw)
        with patch.object(similar, "_features", side_effect=AssertionError("did not reuse features")):
            self.assertEqual(self.match(self.folder), expected)
        # Changed vector, current ID, date and pixel count must override the old ranking.
        self.rows[1] = dict(self.rows[1], id=12, path="new.jpg", width=12, height=10,
                            vector=(-np.frombuffer(self.rows[1]["vector"], "<f4")).tobytes(),
                            taken="2026-08-18 01:02:03")
        fresh = self.match(None)
        self.assertEqual(len(fresh[0]["items"]), 2)
        with patch.object(similar, "_features", side_effect=AssertionError("metadata invalidated cache")):
            self.assertEqual(self.match(self.folder), fresh)

    def test_only_new_and_changed_digests_need_work(self):
        self.match(self.folder)
        self.rows[1] = self.add(2, Image.new("RGB",(40,32),"red"))
        self.rows.append(self.add(5,Image.new("RGB",(40,32),"green")))
        expected = self.match(None)
        with patch.object(similar, "_features", wraps=similar._features) as extract:
            self.assertEqual(self.match(self.folder), expected)
            self.assertEqual([call.args[0]["id"] for call in extract.call_args_list], [2, 5])

    def test_cancel_flushes_incomplete_batch_and_resumes(self):
        stopped = []
        def step(done,total):
            if done:
                stopped.append(done)
        self.assertEqual(self.match(self.folder, step, lambda:bool(stopped)), [])
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM features").fetchone()[0], 1)
        with patch.object(similar, "_features", wraps=similar._features) as extract:
            self.match(self.folder)
            self.assertEqual(extract.call_count, 2)

    def test_corrupt_row_and_old_algorithm_are_rebuilt(self):
        expected = self.match(self.folder)
        pk = bytes.fromhex(self.rows[0]["sha256"])
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("UPDATE features SET payload=zeroblob(length(payload)) WHERE digest=?", (pk,))
        with patch.object(similar, "_features", wraps=similar._features) as extract:
            self.assertEqual(self.match(self.folder), expected)
            self.assertEqual(extract.call_count, 1)
            with patch.object(cache, "VERSION", cache.VERSION+1):
                self.assertEqual(self.match(self.folder), expected)
                self.assertEqual(extract.call_count, 4)

    def test_bad_cache_and_missing_thumbnail_do_not_block_grouping(self):
        expected = self.match(None)
        self.db.write_bytes(b"invalid db")
        self.assertEqual(self.match(self.folder), expected)
        self.assertEqual(self.match(self.db), expected)
        self.db.unlink()
        path = Path(self.rows[1]["thumb"])
        backup = path.read_bytes()
        path.write_bytes(b"not a picture")
        self.assertEqual(len(self.match(self.folder)[0]["items"]), 2)
        path.write_bytes(backup)
        with patch.object(similar, "_features", wraps=similar._features) as extract:
            self.assertEqual(self.match(self.folder), expected)
            self.assertEqual(extract.call_count, 1)


if __name__ == "__main__":
    unittest.main()
