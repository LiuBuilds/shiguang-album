"""Automatic face metadata, using a disposable D: database and synthetic PNGs."""
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from PIL import Image

from catalog import Catalog


LEFT = dict(name="甲", x=0.1, y=0.2, w=0.2, h=0.3)
RIGHT = dict(name="乙", x=0.6, y=0.2, w=0.2, h=0.3)


class AutoCatalogTest(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory(dir=Path(__file__).resolve().parent / "tmp")
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.photos = self.root / "photos"
        self.photos.mkdir()
        for n in range(4):
            Image.new("RGB", (80, 60), (64, 24, n * 52)).save(self.photos / f"{n}.png")
        self.catalog = Catalog(self.root / "data")
        self.catalog.scan(self.photos, lambda _: ("测试", .9, b""),
                          lambda *_: None, lambda: False)
        self.a, self.b, self.c, self.d = sorted(p["id"] for p in self.catalog.items())

    def rev(self):
        with self.catalog._connect() as db:
            return db.execute("SELECT rev FROM face_revision WHERE id=1").fetchone()[0]

    def automatic(self, pk, *rects):
        with self.catalog._connect() as db:
            for i, rect in enumerate(rects):
                db.execute("""INSERT INTO faces(photo_id,position,name,x,y,w,h,automatic)
                              VALUES(?,?,?,?,?,?,?,1)""",
                           (pk, i, rect["name"], rect["x"], rect["y"], rect["w"], rect["h"]))

    def test_migrate_legacy_faces_once(self):
        # Populate the pre-upgrade schema without any application hooks.
        data = self.root / "old"
        data.mkdir()
        connection = sqlite3.connect(data / "catalog.sqlite3")
        try:
            with connection:
                connection.executescript("""
                    CREATE TABLE faces(
                        photo_id INTEGER NOT NULL REFERENCES photos(id) ON DELETE CASCADE,
                        position INTEGER NOT NULL, name TEXT NOT NULL, x REAL NOT NULL,
                        y REAL NOT NULL, w REAL NOT NULL, h REAL NOT NULL,
                        PRIMARY KEY(photo_id,position)
                    ) WITHOUT ROWID;
                    INSERT INTO faces VALUES(1,0,'甲',0.1,0.2,0.2,0.3);
                """)
        finally:
            connection.close()
        old = Catalog(data)
        old.scan(self.photos, lambda _: ("测试", .9, b""), lambda *_: None, lambda: False)
        self.assertEqual(old.faces(1), [LEFT])
        self.assertEqual(Catalog(data).manual_people(), {"甲": {1}})
        with old._connect() as db:
            self.assertEqual(db.execute("SELECT automatic FROM faces").fetchone()[0], 0)
            self.assertFalse(db.execute("PRAGMA foreign_key_check").fetchall())

    def test_manual_source_automatic_search_and_stable_reordering(self):
        c = self.catalog
        self.assertEqual(self.rev(), 0)
        c.set_faces(self.a, [LEFT, RIGHT])
        rev = self.rev()
        self.assertEqual(rev, 2)
        self.automatic(self.b, LEFT, RIGHT)
        self.assertEqual(self.rev(), rev)
        self.assertEqual(c.people(), {"甲": {self.a, self.b}, "乙": {self.a, self.b}})
        self.assertEqual(c.manual_people(), {"甲": {self.a}, "乙": {self.a}})
        c.set_faces(self.a, [RIGHT, LEFT])
        self.assertEqual(c.faces(self.a), [RIGHT, LEFT])
        c.set_faces(self.b, list(reversed(c.faces(self.b))))
        self.assertEqual(c.faces(self.b), [dict(RIGHT, automatic=True), dict(LEFT, automatic=True)])
        c.set_faces(self.b, [LEFT, RIGHT])  # Compatibility with callers omitting flags.
        self.assertEqual(c.faces(self.b), [dict(LEFT, automatic=True), dict(RIGHT, automatic=True)])
        self.assertEqual(self.rev(), rev)
        self.assertEqual(c.rejections(self.b), [])

    def test_manual_override_invalidates_comparison_and_records_rejected_location(self):
        c = self.catalog
        c.set_faces(self.a, [LEFT, RIGHT])
        self.automatic(self.b, LEFT, RIGHT)
        with c._connect() as db:
            db.executemany("INSERT INTO face_cache VALUES (?,3,?,?)",
                           [(pk, b"feature", "previous") for pk in (self.a, self.b)])
        renamed = dict(LEFT, name="丙", automatic=True)
        c.set_faces(self.b, [renamed])
        self.assertEqual(c.faces(self.b), [dict(LEFT, name="丙")])
        self.assertCountEqual(c.rejections(self.b), [LEFT, RIGHT])
        self.assertEqual(c.manual_people()["丙"], {self.b})
        with c._connect() as db:
            self.assertEqual([tuple(r) for r in db.execute(
                "SELECT version,features,compared FROM face_cache ORDER BY photo_id")],
                [(3, b"feature", "previous"), (3, b"feature", "")])
        c.set_faces(self.b, [dict(LEFT, automatic=True)])
        self.assertEqual(c.faces(self.b), [LEFT])
        self.assertCountEqual(c.rejections(self.b), [dict(LEFT, name="丙"), RIGHT])
        c.set_faces(self.b, [])
        self.assertEqual(len(c.rejections(self.b)), 3)

    def test_cannot_forge_automatic_and_can_confirm_an_existing_match(self):
        c = self.catalog
        c.set_faces(self.a, [dict(LEFT, automatic=True)])
        self.assertEqual(c.faces(self.a), [LEFT])
        self.automatic(self.b, LEFT)
        self.automatic(self.c, LEFT)
        c.set_faces(self.b, [dict(LEFT, automatic=False)])
        self.assertEqual(c.faces(self.b), [LEFT])
        c.set_faces(self.c, [dict(LEFT, x=.12, automatic=True)])
        self.assertEqual(c.faces(self.c), [dict(LEFT, x=.12)])
        self.assertEqual(c.rejections(self.c), [LEFT])
        self.assertEqual(c.manual_people(), {"甲": {self.a, self.b, self.c}})

    def test_last_source_rename_and_same_name_move(self):
        c = self.catalog
        c.set_faces(self.a, [LEFT, RIGHT])
        self.automatic(self.b, LEFT, RIGHT)
        c.set_faces(self.a, [dict(LEFT, x=.12), RIGHT])
        self.assertEqual(len(c.faces(self.b)), 2)
        c.set_faces(self.a, [dict(LEFT, name="丙"), RIGHT])
        self.assertEqual(c.faces(self.b), [dict(RIGHT, automatic=True)])
        self.assertNotIn("甲", c.people())
        c.set_faces(self.a, [])
        self.assertFalse(c.faces(self.b))
        self.assertFalse(c.rejections(self.b))  # Revocation is not a user rejection.

    def test_hidden_reference_and_hidden_target(self):
        c = self.catalog
        c.set_faces(self.a, [LEFT, RIGHT])
        c.set_faces(self.b, [LEFT])
        self.automatic(self.c, LEFT, RIGHT)
        self.automatic(self.d, LEFT)
        before = self.rev()
        c.set_hidden([self.d], True)
        self.assertEqual(self.rev(), before)
        c.set_hidden([self.a], True)
        self.assertEqual(self.rev(), before + 1)
        self.assertEqual(c.people(), {"甲": {self.b, self.c}})
        self.assertEqual(c.manual_people(), {"甲": {self.b}})
        self.assertEqual(c.faces(self.c), [dict(LEFT, automatic=True)])
        c.set_hidden([self.b], True)
        self.assertEqual(self.rev(), before + 2)
        self.assertFalse(c.faces(self.c))
        self.assertFalse(c.faces(self.d))
        self.assertFalse(c.people())
        c.set_hidden([self.a, self.b, self.d], False)
        self.assertEqual(self.rev(), before + 4)
        self.assertEqual(c.people(), {"甲": {self.a, self.b}, "乙": {self.a}})

    def test_quarantine_and_restore_reference_visibility(self):
        c = self.catalog
        c.set_faces(self.a, [LEFT])
        self.automatic(self.b, LEFT)
        before = self.rev()
        with c._connect() as db:
            db.execute("INSERT INTO quarantine VALUES(?,?,?,'held')",
                       (self.a, str(self.root / "reserved"), "test"))
        self.assertEqual(self.rev(), before + 1)
        self.assertFalse(c.people())
        self.assertFalse(c.faces(self.b))
        self.assertEqual(c.faces(self.a), [LEFT])
        with c._connect() as db:
            db.execute("DELETE FROM quarantine WHERE photo_id=?", (self.a,))
        self.assertEqual(self.rev(), before + 2)
        self.assertEqual(c.manual_people(), {"甲": {self.a}})

    def test_cascade_delete_revokes_auto_and_removes_cache_and_rejections(self):
        c = self.catalog
        c.set_faces(self.a, [LEFT, RIGHT])
        c.set_faces(self.a, [LEFT])
        self.automatic(self.b, LEFT)
        rev = self.rev()
        with c._connect() as db:
            db.execute("INSERT INTO face_cache VALUES (?,3,?,?)", (self.a, b"features", "sig"))
            db.execute("DELETE FROM photos WHERE id=?", (self.a,))
            self.assertFalse(db.execute("SELECT * FROM face_cache").fetchall())
            self.assertFalse(db.execute("PRAGMA foreign_key_check").fetchall())
        self.assertEqual(self.rev(), rev + 1)
        self.assertFalse(c.rejections(self.a))
        self.assertFalse(c.faces(self.b))
        self.assertFalse(Catalog(c.data_dir).people())


if __name__ == "__main__":
    unittest.main()
