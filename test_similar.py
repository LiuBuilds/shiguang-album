import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageOps

from similar import find_groups


def _picture():
    image = Image.new("RGB", (512, 384), "#77b2eb")
    draw = ImageDraw.Draw(image)
    draw.ellipse((350, 23, 455, 128), fill="#f5d785")
    draw.polygon(((0, 192), (117, 65), (245, 195), (322, 123), (511, 231),
                  (511, 383), (0, 383)), fill="#39785a")
    draw.rectangle((73, 225, 235, 337), fill="#e2d8aa")
    draw.polygon(((32, 224), (152, 143), (284, 224)), fill="#d75333")
    for x in range(83, 215, 31):
        draw.rectangle((x, 238, x + 21, 276), fill="#314468", outline="white", width=3)
    for x in range(260, 488, 13):
        draw.line((x, 333, x + 6, 279 + x % 23), fill="#daef79", width=2)
    return image


def _vector(cosine=1.0):
    x = np.zeros(512, dtype="<f4")
    x[0], x[1] = cosine, np.sqrt(1 - cosine ** 2)
    return x.tobytes()


class SimilarTest(unittest.TestCase):
    def setUp(self):
        tmp = Path(__file__).resolve().parent / "tmp"
        tmp.mkdir(exist_ok=True)
        work = TemporaryDirectory(dir=tmp)
        self.addCleanup(work.cleanup)
        self.folder = Path(work.name)
        self.rows = []

    def add(self, image, seconds=0, **kwargs):
        idx = len(self.rows) + 1
        path = self.folder / f"thumbnail{idx}.jpg"
        image.save(path, quality=kwargs.pop("quality", 89))
        data = path.read_bytes()
        row = dict(id=idx, kind="photo", path=str(self.folder / f"unavailable{idx}.jpg"),
                   thumb=str(path), taken=f"2026-10-01 13:02:{seconds:02}", taken_source="exif",
                   sha256=hashlib.sha256(data).hexdigest(), vector=_vector(), size=len(data),
                   width=4000, height=3000)
        row.update(kwargs)
        self.rows.append(row)
        return row

    def groups(self):
        progress = []
        results = find_groups(self.rows, lambda n, m: progress.append((n, m)), lambda: False)
        self.assertEqual(progress[-1][0], progress[-1][1])
        self.assertEqual(progress, sorted(progress))
        return results

    def test_burst_prefers_sharper_larger_original(self):
        im = _picture()
        soft = self.add(im.filter(ImageFilter.GaussianBlur(2)), width=800, height=600)
        keeper = self.add(im, 1, vector=_vector(.96))
        other = self.add(ImageOps.mirror(im), 1)
        before = [Path(r["thumb"]).read_bytes() for r in self.rows]
        groups = self.groups()
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["items"], [keeper, soft])
        self.assertNotIn(other, groups[0]["items"])
        self.assertEqual(set(groups[0]["reasons"]), {1, 2})
        self.assertTrue(.8 < groups[0]["confidence"] < 1)
        self.assertEqual(before, [Path(r["thumb"]).read_bytes() for r in self.rows])

    def test_recompressed_copy_and_duplicates(self):
        im = _picture()
        original = self.add(im)
        self.add(im, 56, quality=72, taken="2021-01-01 15:50:00", vector=_vector(.98))
        self.add(im)
        group, = self.groups()
        self.assertEqual({r["id"] for r in group["items"]}, {1, 2, 3})
        self.assertIn(original, group["items"])
        self.assertIn("完全重复", group["reasons"][3])

    def test_missing_and_invalid_thumbs_exact_only(self):
        a = self.add(_picture())
        b = dict(a, id=2)
        self.rows.extend([b, dict(a, id=3, kind="video")])
        Path(a["thumb"]).write_bytes(b"corrupt")
        group, = self.groups()
        self.assertEqual(group["items"], [a, b])
        self.assertEqual(group["confidence"], 1.)
        self.assertIn("完全重复", group["reasons"][1])
        Path(a["thumb"]).unlink()
        self.assertEqual(self.groups(), [group])

    def test_semantic_match_or_layout_alone_is_insufficient(self):
        image = _picture()
        self.add(image)
        self.add(ImageOps.mirror(image), 1)
        self.add(image, 2, vector=_vector(.3), quality=79)
        self.add(Image.new("RGB", (512, 384), "white"), 3)
        self.add(Image.new("RGB", (512, 384), "gray"), 4)
        self.assertEqual(self.groups(), [])

    def test_no_transitive_merge_and_cancellation(self):
        image = _picture()
        for angle in (0, .42, .84):
            row = self.add(image, 2, vector=_vector(np.cos(angle)), sha256=str(angle))
            row["width"] = round(4000 - 1600 * angle)
        group, = self.groups()
        self.assertEqual([r["id"] for r in group["items"]], [1, 2])
        stopped = []
        self.assertEqual(find_groups(self.rows, lambda n, m: stopped.append(n) if n else None,
                                     lambda: bool(stopped)), [])
        self.assertEqual(find_groups([], lambda *_: None, lambda: False), [])


if __name__ == "__main__":
    unittest.main()
