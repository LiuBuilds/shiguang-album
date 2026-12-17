"""Uses only disposable, generated images; no access to the user's photo folders."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from PIL import Image
from PIL.TiffImagePlugin import IFDRational

from catalog import Catalog, _read_photo, _rename_locked


def _save_geotagged(path, ns="N", ew="E", minutes=30):
    exif = Image.Exif()
    exif[34853] = {
        1: ns, 2: (IFDRational(31), IFDRational(minutes), IFDRational(5, 2)),
        3: ew, 4: (IFDRational(120), IFDRational(15), IFDRational(0)),
    }
    Image.new("RGB", (80, 50), "orange").save(path, exif=exif)


class CatalogTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        self.src = self.base / "家庭 照片"
        self.src.mkdir()
        self.catalog = Catalog(self.base / "索引")
        self.classified = []

    def classify(self, image):
        self.classified.append((image.mode, image.size))
        return "风景", 0.75, b"abc"

    def scan(self, folder=None, **kwargs):
        return self.catalog.scan(folder or self.src, self.classify,
                                 kwargs.pop("progress", lambda *args: None),
                                 kwargs.pop("cancelled", lambda: False), **kwargs)

    def test_hide_persists_without_leaking_or_moving(self):
        first = self.src/"one.png"
        Image.new("RGB",(80,50),"red").save(first)
        original=first.read_bytes()
        (self.src/"copy.png").write_bytes(original)
        self.scan()
        a,b=[r["id"] for r in self.catalog.items()]
        self.catalog.add_to_album("春游",[a])
        self.catalog.set_faces(a,[dict(name="晓星",x=0,y=0,w=0.4,h=0.5)])
        self.catalog.set_category(a,"手动")
        self.catalog.set_hidden([a], True)
        self.scan()
        cat=Catalog(self.catalog.data_dir)
        self.assertEqual([r["id"] for r in cat.hidden()],[a])
        self.assertEqual([r["id"] for r in cat.items()],[b])
        self.assertFalse(cat.items()[0]["duplicate"])
        self.assertEqual(cat.albums()["春游"],set())
        self.assertEqual(cat.people(),{})
        with self.assertRaises(ValueError):
            cat.forget(self.src)
        with self.assertRaises(ValueError):
            cat.set_hidden([b,99999],True)
        self.assertEqual([r["id"] for r in cat.items()],[b])
        cat.set_hidden([a],False)
        self.assertEqual(cat.people(),{"晓星":{a}})
        self.assertEqual(cat.albums()["春游"],{a})
        self.assertTrue(all(r["duplicate"] for r in cat.items()))
        self.assertEqual(cat.items()[0]["category"],"手动")
        self.assertEqual(first.read_bytes(),original)

    def test_recycle_only_after_verified_shell_success(self):
        original=self.src/"pic.png"
        Image.new("RGB",(90,50),"red").save(original)
        self.scan()
        row=self.catalog.items()[0]
        with patch("recycle.recycle_photo",side_effect=OSError("无法回收")):
            with self.assertRaises(OSError):
                self.catalog.recycle_one(row)
        self.assertTrue(original.exists())
        self.assertEqual(self.catalog.items()[0]["id"],row["id"])
        self.catalog.set_hidden([row["id"]],True)
        with patch("recycle.recycle_photo",side_effect=lambda p:p.rename(self.base/"simulated.png")) as call:
            with self.assertRaises(ValueError):
                self.catalog.recycle_one(row)
            call.assert_not_called()
            self.catalog.recycle_one(row,hidden=True)
            call.assert_called_once_with(original)
        self.assertEqual(self.catalog.hidden(),[])
        self.assertFalse(self.catalog.items())
        self.assertTrue((self.base/"simulated.png").is_file())

    def test_review_recycle_rechecks_keeper_and_never_deletes_it(self):
        for name in ("keep.png","other.png"):
            Image.new("RGB",(84,70),"blue").save(self.src/name)
        self.scan()
        keep,other=self.catalog.items()
        with patch("recycle.recycle_photo",side_effect=lambda p:p.rename(self.base/"test_moved.png")) as call:
            with self.assertRaises(ValueError):
                self.catalog.recycle_one(keep,keeper=keep)
            caller=Path(keep["path"])
            old=caller.read_bytes()
            caller.write_bytes(b"x"*len(old))
            os.utime(caller,ns=(keep["mtime_ns"],keep["mtime_ns"]))
            with self.assertRaises(ValueError):
                self.catalog.recycle_one(other,keeper=keep)
            call.assert_not_called()
            caller.write_bytes(old)
            os.utime(caller,ns=(keep["mtime_ns"],keep["mtime_ns"]))
            self.catalog.recycle_one(other,keeper=keep)
            call.assert_called_once_with(Path(other["path"]))
            self.assertEqual(self.catalog.items()[0]["id"],keep["id"])
            self.assertEqual(caller.read_bytes(),old)

    def test_changed_photo_never_sent_to_shell(self):
        path=self.src/"orig.png"
        Image.new("RGB",(70,50),"red").save(path)
        self.scan()
        row=self.catalog.items()[0]
        path.write_bytes(b"x"*row["size"])
        os.utime(path,ns=(row["mtime_ns"],row["mtime_ns"]))
        with patch("recycle.recycle_photo") as call:
            with self.assertRaises(ValueError):
                self.catalog.recycle_one(row)
            call.assert_not_called()
        self.assertTrue(path.exists())

    def test_separate_family_storage_excluded_from_main_scan(self):
        family=self.src/"private"
        family.mkdir()
        Image.new("RGB",(80,50),"blue").save(family/"member.png")
        with patch("catalog._FAMILY_ROOTS",{family}):
            self.assertEqual(self.scan()["done"],0)
            with self.assertRaises(ValueError):
                self.scan(family)

    def test_orientation_time_and_manual_override(self):
        directory = self.src / "相机"
        directory.mkdir()
        photo = directory / "旋转.JPG"
        exif = Image.Exif()
        exif[274] = 6
        exif[36867] = "2024:05:12 08:23:59"
        Image.new("RGB", (90, 60), "red").save(photo, exif=exif)
        original = photo.read_bytes()
        self.assertEqual(self.scan()["added"], 1)
        row, = self.catalog.items()
        self.assertEqual(self.classified, [("RGB", (60, 90))])
        self.assertEqual((row["width"], row["height"]), (60, 90))
        self.assertEqual(row["taken"], "2024-05-12 08:23:59")
        self.assertEqual(row["taken_source"], "exif")
        self.assertEqual(row["vector"], b"abc")
        with Image.open(row["thumb"]) as preview:
            self.assertEqual(preview.size, (60, 90))
        self.catalog.set_category(row["id"], "全家福")
        self.assertEqual(self.scan()["skipped"], 1)
        self.assertEqual(len(self.classified), 1)
        updated, = Catalog(self.catalog.data_dir).items()
        self.assertTrue(updated["manual"])
        self.assertEqual(updated["category"], "全家福")
        self.assertEqual(updated["predicted"], "风景")
        self.catalog.set_category(row["id"], None)
        self.assertEqual(self.catalog.items()[0]["category"], "风景")
        self.assertEqual(photo.read_bytes(), original)

    def test_duplicate_across_sources_and_safe_removal(self):
        inbox = self.base / "手机接收"
        inbox.mkdir()
        first = self.src / "相机.png"
        second = inbox / "上传.png"
        Image.new("RGBA", (64, 60), "blue").save(first)
        second.write_bytes(first.read_bytes())
        self.scan()
        self.scan(inbox)
        a, b = self.catalog.items()
        self.assertTrue(a["duplicate"] and b["duplicate"])
        self.assertEqual(a["thumb"], b["thumb"])
        self.assertEqual(len(self.classified), 1)
        self.catalog.forget(self.src)
        self.assertTrue(Path(a["thumb"]).is_file())
        self.assertFalse(self.catalog.items()[0]["duplicate"])
        self.catalog.forget(inbox)
        self.assertFalse(Path(a["thumb"]).exists())
        self.assertEqual(self.catalog.roots(), [])
        self.assertEqual(first.read_bytes(), second.read_bytes())

    def test_limit_cancellation_errors_and_rescan(self):
        for i in range(4):
            Image.new("RGB", (20 + i, 17), "red").save(self.src / f"{i}.png")
        self.assertEqual(self.scan(limit=2)["done"], 2)
        self.assertEqual(self.scan()["added"], 2)
        (self.src / "3.png").unlink()
        self.scan(limit=1)
        self.assertEqual(len(self.catalog.items()), 4)
        counts = []
        result = self.scan(progress=lambda done, *_: counts.append(done),
                           cancelled=lambda: 1 in counts)
        self.assertTrue(result["cancelled"])
        self.assertEqual(result["done"], 1)
        self.assertEqual(len(self.catalog.items()), 4)
        broken = self.src / "bad.jpg"
        broken.write_bytes(b"invalid image")
        result = self.scan()
        self.assertEqual(result["failed"], 1)
        self.assertIn("bad.jpg", result["errors"][0])
        self.assertEqual(len(self.catalog.items()), 4)
        broken.unlink()
        self.assertEqual(self.scan()["removed"], 1)
        self.assertEqual(len(self.catalog.items()), 3)

    def test_new_content_drops_old_override(self):
        path = self.src / "更新.png"
        Image.new("RGB", (10, 15), "red").save(path)
        self.scan()
        row, = self.catalog.items()
        self.catalog.set_category(row["id"], "家人")
        Image.new("RGB", (210, 130), "orange").save(path)
        self.scan()
        after, = self.catalog.items()
        self.assertFalse(after["manual"])
        self.assertNotEqual(after["sha256"], row["sha256"])
        self.assertFalse(Path(row["thumb"]).exists())
        Path(after["thumb"]).unlink()
        self.scan()
        self.assertTrue(Path(after["thumb"]).exists())
        self.assertEqual(len(self.classified), 2)

    def test_bulk_category_is_atomic_and_can_be_reset(self):
        for i in range(3):
            Image.new("RGB", (30 + i, 15), "red").save(self.src / f"{i}.png")
        self.scan()
        a, b, c = [row["id"] for row in self.catalog.items()]
        self.catalog.set_categories([a, b, a], " 家庭聚餐 ")
        with self.assertRaises(ValueError):
            self.catalog.set_categories([b, c, -1], "运动")
        with self.assertRaises(ValueError):
            self.catalog.set_categories([a], "  ")
        self.assertEqual({r["id"]: r["category"] for r in self.catalog.items()},
                         {a: "家庭聚餐", b: "家庭聚餐", c: "风景"})
        self.catalog.set_categories([a, b], None)
        self.assertTrue(all(not r["manual"] for r in self.catalog.items()))

    def test_albums_persist_and_do_not_change_source_files(self):
        originals = {}
        for i in range(2):
            path = self.src / f"{i}.png"
            Image.new("RGB", (30 + i, 15), "red").save(path)
            originals[path] = path.read_bytes()
        self.scan()
        a, b = [row["id"] for row in self.catalog.items()]
        self.catalog.add_to_album(" 亲子游 ", [])
        self.catalog.add_to_album("春节", [a, a, b])
        self.catalog.add_to_album("春节", [b])
        self.catalog.add_to_album("全家福", [a])
        expected = {"亲子游": set(), "春节": {a, b}, "全家福": {a}}
        self.assertEqual(Catalog(self.catalog.data_dir).albums(), expected)
        with self.assertRaises(ValueError):
            self.catalog.add_to_album(" ", [])
        with self.assertRaises(ValueError):
            self.catalog.add_to_album("新建", [a, -1])
        self.assertEqual(self.catalog.albums(), expected)
        self.catalog.remove_from_album("春节", [a])
        self.assertEqual(self.catalog.albums()["春节"], {b})
        self.catalog.delete_album("亲子游")
        self.catalog.delete_album("春节")
        self.assertEqual(self.catalog.albums(), {"全家福": {a}})
        self.assertEqual(len(self.catalog.items()), 2)
        self.catalog.forget(self.src)
        self.assertEqual(self.catalog.albums(), {"全家福": set()})
        self.assertEqual({path: path.read_bytes() for path in originals}, originals)

    def test_only_identical_content_keeps_album_membership_on_rescan(self):
        path = self.src / "更新.png"
        Image.new("RGB", (10, 15), "red").save(path)
        self.scan()
        row, = self.catalog.items()
        self.catalog.add_to_album("纪念日", [row["id"]])
        Path(row["thumb"]).unlink()
        self.scan()
        self.assertEqual(self.catalog.albums(), {"纪念日": {row["id"]}})
        Image.new("RGB", (40, 35), "blue").save(path)
        self.scan()
        self.assertEqual(self.catalog.albums(), {"纪念日": set()})
        with self.assertRaises(ValueError):
            self.catalog.add_to_album("纪念日", [row["id"]])

    def test_capture_time_source_and_legacy_database(self):
        Image.new("RGB", (45, 45), "blue").save(self.src / "无日期.png")
        self.scan()
        original, = self.catalog.items()
        self.assertEqual(original["taken_source"], "mtime")
        self.assertEqual((original["kind"], original["duration"]), ("photo", 0.0))
        with self.catalog._connect() as db:
            db.execute("ALTER TABLE photos DROP COLUMN taken_source")
            db.execute("ALTER TABLE photos DROP COLUMN kind")
            db.execute("ALTER TABLE photos DROP COLUMN duration")
        migrated, = Catalog(self.catalog.data_dir).items()
        self.assertEqual(migrated, dict(original, taken_source="unknown"))

    def test_gps_signs_and_invalid_values(self):
        for ns in "NS":
            for ew in "EW":
                _save_geotagged(self.src / f"{ns}{ew}.jpg", ns, ew)
        _save_geotagged(self.src / "invalid.jpg", minutes=60)
        _save_geotagged(self.src / "bad_ref.jpg", ew="X")
        self.assertEqual(self.scan()["added"], 6)
        for row in self.catalog.items():
            name = Path(row["path"]).stem
            if len(name) == 2:
                self.assertAlmostEqual(row["latitude"], (31.5 + 2.5 / 3600) * (1 if name[0] == "N" else -1))
                self.assertAlmostEqual(row["longitude"], 120.25 if name[1] == "E" else -120.25)
            else:
                self.assertEqual((row["latitude"], row["longitude"]), (None, None))

    def test_buffered_photo_does_not_rewind_the_original(self):
        path = self.src / "地点.jpg"
        _save_geotagged(path)
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        opens = []
        path_open = Path.open

        def guard(p, *args, **kwargs):
            f = path_open(p, *args, **kwargs)
            if p.name == path.name:
                opens.append(p)
                f.seek = Mock(side_effect=AssertionError("source was rewound"))
            return f

        with patch.object(Path, "open", guard):
            result = self.scan()
        self.assertEqual(result["added"], 1, result["errors"])
        self.assertEqual(len(opens), 1)
        row, = self.catalog.items()
        self.assertEqual(row["sha256"], digest)
        self.assertTrue(Path(row["thumb"]).exists())
        self.assertEqual(row["longitude"], 120.25)

    def test_gps_backfill_once_without_changing_labels(self):
        _save_geotagged(self.src / "旅行.jpg", ew="W")
        Image.new("RGB", (30, 30), "white").save(self.src / "无地点.png")
        (self.src / "电影.mov").write_bytes(b"do not open")
        self.assertEqual(self.scan()["added"], 3)
        target = next(r for r in self.catalog.items() if r["longitude"] is not None)
        pid = target["id"]
        self.catalog.add_to_album("旅行", [pid])
        self.catalog.set_category(pid, "亲子")
        self.catalog.set_faces(pid, [dict(name="小明", x=0, y=0, w=0.4, h=0.5)])
        with self.catalog._connect() as db:
            db.execute("ALTER TABLE photos DROP COLUMN latitude")
            db.execute("ALTER TABLE photos DROP COLUMN longitude")
            db.execute("ALTER TABLE photos DROP COLUMN gps_checked")
        self.catalog = Catalog(self.catalog.data_dir)
        self.assertTrue(all(r["longitude"] is None for r in self.catalog.items()))
        original_open = Path.open
        reads = []

        def track(path, *args, **kwargs):
            reads.append(path.name)
            return original_open(path, *args, **kwargs)

        with patch.object(Path, "open", track), patch("catalog._digest") as digest:
            self.assertEqual(self.scan()["skipped"], 3)
            self.assertEqual(self.scan()["skipped"], 3)
        digest.assert_not_called()
        self.assertCountEqual(reads, ["旅行.jpg", "无地点.png"])
        self.assertEqual(len(self.classified), 2)
        updated = next(r for r in self.catalog.items() if r["id"] == pid)
        self.assertEqual((updated["longitude"], updated["category"]), (-120.25, "亲子"))
        self.assertEqual(self.catalog.albums(), {"旅行": {pid}})
        self.assertEqual(self.catalog.people(), {"小明": {pid}})

    def test_face_annotations_and_people_index(self):
        for i in range(2):
            Image.new("RGB", (60, 50), "green").save(self.src / f"{i}.png")
        self.scan()
        a, b = [item["id"] for item in self.catalog.items()]
        left = dict(name="爸爸", x=0, y=0, w=0.4, h=0.5)
        right = dict(name="妈妈", x=0.5, y=0.1, w=0.5, h=0.9)
        self.catalog.set_faces(a, [dict(left, name=" 爸爸 "), right])
        self.catalog.set_faces(b, [left])
        self.assertEqual(Catalog(self.catalog.data_dir).faces(a), [left, right])
        self.assertEqual(self.catalog.people(), {"爸爸": {a, b}, "妈妈": {a}})
        self.catalog.set_faces(a, [right])
        self.assertEqual(self.catalog.people(), {"爸爸": {b}, "妈妈": {a}})
        self.catalog.set_faces(b, [])
        self.assertEqual(self.catalog.faces(b), [])
        self.assertEqual(self.catalog.people(), {"妈妈": {a}})
        self.catalog.forget(self.src)
        self.assertEqual(self.catalog.faces(a), [])
        self.assertEqual(self.catalog.people(), {})

    def test_invalid_faces_leave_previous_annotations_intact(self):
        path = self.src / "人像.png"
        Image.new("RGB", (60, 50), "green").save(path)
        self.scan()
        photo_id = self.catalog.items()[0]["id"]
        valid = dict(name="甲" * 32, x=0.1, y=0.2, w=0.3, h=0.4)
        self.catalog.set_faces(photo_id, [valid])
        for invalid in ({"name": " "}, {"name": "甲" * 33}, {"name": None},
                        {"x": -0.01}, {"x": 0.8}, {"y": 0.9}, {"w": 0}, {"h": -1},
                        {"x": float("nan")}, {"y": float("inf")}, {"w": "0.1"}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.catalog.set_faces(photo_id, [dict(valid, name="乙"), dict(valid, **invalid)])
            self.assertEqual(self.catalog.faces(photo_id), [valid])
        Image.new("RGB", (140, 130), "blue").save(path)
        self.scan()
        self.assertEqual(self.catalog.people(), {})
        with self.assertRaises(ValueError):
            self.catalog.set_faces(photo_id, [valid])

    def test_video_index_and_counting(self):
        for directory in ("$RECYCLE.BIN", "system volume information", "RECYCLER"):
            (self.src / directory).mkdir()
            (self.src / directory / "ignored.mp4").write_bytes(b"skip")
        (self.src / "movie.MOV").write_bytes(b"temporary video placeholder")
        (self.src / "broken.mkv").write_bytes(b"broken")
        Image.new("RGB", (28, 16), "blue").save(self.src / "photo.png")
        counts = []

        def probe(path):
            if path.name == "broken.mkv":
                raise OSError("Unsupported codec")
            return Image.new("RGB", (160, 90)), 8.25, 1920, 1080, "2023-01-02 03:04:05"

        video = Mock(probe_video=Mock(side_effect=probe))
        original_open = Path.open
        def reject_video(path, *args, **kwargs):
            if path.suffix.lower() in (".mov",".mkv"):
                raise AssertionError("video bytes accessed")
            return original_open(path,*args,**kwargs)
        with patch.dict("sys.modules", video=video), patch.object(Path,"open",reject_video):
            result = self.scan(counting=counts.append)
            self.assertEqual(result["total"], 3)
            self.assertEqual(result["added"], 3)
            self.assertEqual(self.scan()["skipped"], 3)
        video.probe_video.assert_not_called()
        self.assertEqual(counts[0], 0)
        self.assertEqual(counts[-1], 3)
        self.assertEqual(len(self.classified), 1)
        items = {Path(row["path"]).name: row for row in self.catalog.items()}
        movie = items["movie.MOV"]
        self.assertEqual((movie["kind"], movie["category"], movie["vector"]), ("video", "视频", b""))
        self.assertEqual(movie["taken_source"], "mtime")
        self.assertEqual((movie["duration"],movie["width"],movie["height"]), (0.0,0,0))
        self.assertFalse(Path(movie["thumb"]).exists())
        broken = items["broken.mkv"]
        self.assertFalse(Path(broken["thumb"]).exists())
        self.assertEqual(broken["taken_source"], "mtime")
        self.assertEqual((broken["duration"], broken["width"], broken["height"]), (0, 0, 0))

    def test_cancel_during_large_file_hash(self):
        path = self.src / "large.jpg"
        path.write_bytes(b"x" * (5 * 1024 * 1024))
        ticks = []

        def cancelled():
            if ticks:
                ticks.append(True)
            return len(ticks) >= 4

        video = Mock()
        with patch.dict("sys.modules", video=video):
            result = self.scan(cancelled=cancelled, progress=lambda *args: ticks.append(True))
        self.assertTrue(result["cancelled"])
        self.assertEqual((result["done"], result["failed"]), (0, 0))
        self.assertEqual(self.catalog.items(), [])
        video.probe_video.assert_not_called()

    def test_prefetch_is_bounded_and_processing_stays_on_scan_thread(self):
        for i in range(7):
            Image.new("RGB", (30 + i, 30), "green").save(self.src / f"{i}.png")
        scan_thread = threading.get_ident()
        first_reads = threading.Barrier(3, timeout=5)
        readers, callbacks, order = set(), set(), []

        def read(path):
            readers.add(threading.current_thread())
            if int(path.stem) < 3:
                first_reads.wait()
            return _read_photo(path)

        def classify(image):
            callbacks.add(threading.get_ident())
            order.append(image.width)
            return self.classify(image)

        def cancelled():
            callbacks.add(threading.get_ident())
            return False

        with patch("catalog._read_photo", side_effect=read) as worker:
            report = self.catalog.scan(self.src, classify, lambda *args: None, cancelled, prefetch=True)
        self.assertEqual(report["added"], 7, report["errors"])
        self.assertEqual(worker.call_count, 7)
        self.assertEqual(len(readers), 3)
        self.assertFalse(any(t.is_alive() for t in readers))
        self.assertEqual(callbacks, {scan_thread})
        self.assertEqual(order, list(range(30, 37)))
        for row in self.catalog.items():
            path = Path(row["path"])
            self.assertEqual(row["mtime_ns"], path.stat().st_mtime_ns)
            self.assertEqual(row["sha256"], hashlib.sha256(path.read_bytes()).hexdigest())

    def test_prefetch_bypasses_existing_video_trial_and_large_files(self):
        path = self.src / "image.png"
        Image.new("RGB", (30, 30), "green").save(path)
        with patch("catalog._read_photo") as reader:
            self.assertEqual(self.scan(prefetch=True, limit=1)["added"], 1)
            (self.src / "video.mp4").write_bytes(b"do not open")
            result = self.scan(prefetch=True)
            self.assertEqual((result["skipped"], result["added"]), (1, 1))
        reader.assert_not_called()
        big = self.src / "large.bmp"
        Image.new("RGB", (30, 30), "blue").save(big)
        with patch("catalog._BUFFER_LIMIT", 64):
            self.assertIsNone(_read_photo(big))
            self.assertEqual(self.scan(prefetch=True)["added"], 1)

    def test_prefetch_stop_joins_workers_and_does_not_read_beyond_window(self):
        for i in range(7):
            Image.new("RGB", (50 + i, 30), "red").save(self.src / f"{i}.png")
        stop = threading.Event()
        reads, workers = [], set()

        def read(path):
            reads.append(path.name)
            workers.add(threading.current_thread())
            return _read_photo(path)

        def progress(done, *_):
            if done == 1:
                stop.set()

        with patch("catalog._read_photo", side_effect=read):
            report = self.scan(prefetch=True, cancelled=stop.is_set, progress=progress)
        self.assertTrue(report["cancelled"])
        self.assertEqual((report["done"], report["failed"]), (1, 0))
        self.assertLessEqual(set(reads), {"0.png", "1.png", "2.png"})
        self.assertFalse(any(t.is_alive() for t in workers))
        self.assertEqual(self.scan(prefetch=True)["added"], 6)

    def test_scope_and_background_thread(self):
        Image.new("RGB", (30, 30), "green").save(self.src / "test.png")
        with ThreadPoolExecutor(1) as pool:
            result = pool.submit(self.scan, self.base).result()
        self.assertEqual(result["done"], 1)
        self.assertEqual(self.scan(self.base)["total"], 1)
        with self.assertRaises(ValueError):
            self.scan(self.src)
        with self.assertRaises(ValueError):
            self.scan(self.catalog.thumbs)
        with self.assertRaises(ValueError):
            self.scan(self.base / "离线磁盘")

    def _pair(self):
        keeper = self.src / "保留.jpg"
        other = self.src / "另一张.jpg"
        Image.new("RGB", (25, 35), "blue").save(keeper)
        other.write_bytes(keeper.read_bytes())
        self.scan()
        ids = {Path(r["path"]).name: r["id"] for r in self.catalog.items()}
        return keeper, other, ids[keeper.name], ids[other.name]

    def test_quarantine_roundtrip_and_rescan(self):
        keeper, other, keep_id, pid = self._pair()
        original = keeper.read_bytes()
        self.catalog.set_category(pid, "自选")
        self.catalog.add_to_album("夏天", [pid])
        self.catalog.set_faces(pid, [dict(name="朋友", x=0, y=0, w=1, h=1)])
        self.assertEqual(self.catalog.quarantine([pid], keep_id), 1)
        self.assertEqual(keeper.read_bytes(), original)
        self.assertFalse(other.exists())
        remaining, = self.catalog.items()
        self.assertFalse(remaining["duplicate"])
        held, = self.catalog.quarantined()
        self.assertEqual(held["id"], pid)
        self.assertEqual(Path(held["quarantine_path"]).read_bytes(), original)
        self.assertEqual(self.catalog.people(), {})
        self.assertEqual(self.catalog.albums()["夏天"], set())
        self.assertEqual(self.scan()["total"], 1)
        with self.assertRaises(ValueError):
            self.catalog.forget(self.src)
        with self.assertRaises(ValueError):
            self.scan(Path(held["quarantine_path"]).parent)
        self.catalog = Catalog(self.catalog.data_dir)
        self.assertEqual(self.catalog.restore([pid]), 1)
        self.assertEqual(other.read_bytes(), original)
        self.assertEqual(self.catalog.quarantined(), [])
        self.assertEqual(self.catalog.people(), {"朋友": {pid}})
        self.assertEqual(self.catalog.albums()["夏天"], {pid})
        self.assertEqual(next(r["category"] for r in self.catalog.items() if r["id"] == pid), "自选")
        self.assertTrue(all(r["duplicate"] for r in self.catalog.items()))

    def test_quarantine_conflict_preserves_both_files(self):
        keeper, other, keep_id, pid = self._pair()
        self.catalog.quarantine([pid], keep_id)
        other.write_bytes(b"file from elsewhere")
        self.assertEqual(self.scan()["failed"], 1)
        with self.assertRaises(ValueError):
            self.catalog.restore([pid])
        self.assertEqual(other.read_bytes(), b"file from elsewhere")
        held, = self.catalog.quarantined()
        self.assertEqual(Path(held["quarantine_path"]).read_bytes(), keeper.read_bytes())
        other.rename(self.src / "conflict.tmp")
        self.assertEqual(self.catalog.restore([pid]), 1)

    def test_quarantine_refuses_invalid_selection_and_changed_files(self):
        (self.src / "video.mp4").write_bytes(b"video")
        keeper, other, keep_id, pid = self._pair()
        video_id = next(row["id"] for row in self.catalog.items() if row["kind"] == "video")
        for ids, keep in (([], keep_id), ([pid], pid), ([pid, -1], keep_id),
                          ([pid], video_id), ([pid, video_id], keep_id)):
            with self.assertRaises(ValueError):
                self.catalog.quarantine(ids, keep)
        self.assertEqual(self.catalog.quarantined(), [])
        saved = other.stat()
        other.write_bytes(b"x" * saved.st_size)
        os.utime(other, ns=(saved.st_atime_ns, saved.st_mtime_ns))
        with self.assertRaises(ValueError):
            self.catalog.quarantine([pid], keep_id)
        with self.assertRaises(ValueError):
            self.catalog.quarantine([keep_id], pid)
        self.assertTrue(keeper.exists() and other.exists())

    def test_quarantine_refuses_hard_link_or_unowned_folder(self):
        keeper, other, keep_id, pid = self._pair()
        link = self.src / "link.tmp"
        os.link(keeper, link)
        with self.assertRaises(ValueError):
            self.catalog.quarantine([pid], keep_id)
        link.unlink()
        (self.src / ".拾光待恢复").mkdir()
        with self.assertRaises(ValueError):
            self.catalog.quarantine([pid], keep_id)
        self.assertTrue(keeper.exists() and other.exists())

    def test_recover_interruption_before_and_after_rename(self):
        keeper, other, keep_id, pid = self._pair()
        with patch("catalog._rename_locked", side_effect=OSError("interrupted")):
            with self.assertRaises(OSError):
                self.catalog.quarantine([pid], keep_id)
        self.catalog = Catalog(self.catalog.data_dir)
        self.assertEqual(self.catalog.restore([pid]), 1)
        self.assertEqual(other.read_bytes(), keeper.read_bytes())

        def interrupt(file, target):
            _rename_locked(file, target)
            raise OSError("interrupted after rename")

        with patch("catalog._rename_locked", side_effect=interrupt):
            with self.assertRaises(OSError):
                self.catalog.quarantine([pid], keep_id)
            self.assertFalse(other.exists())
            self.catalog = Catalog(self.catalog.data_dir)
            with self.assertRaises(OSError):
                self.catalog.restore([pid])
        self.assertTrue(other.exists())
        self.catalog = Catalog(self.catalog.data_dir)
        self.assertEqual(self.catalog.restore([pid]), 1)
        self.assertEqual(other.read_bytes(), keeper.read_bytes())
        self.assertEqual(self.catalog.quarantined(), [])


if __name__ == "__main__":
    unittest.main()
