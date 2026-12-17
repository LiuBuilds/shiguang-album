"""Opt-in personal phone searches. Never open the family-space database or a writable catalog."""
from collections import defaultdict
from contextlib import closing
from pathlib import Path
import re
import threading

from catalog import SUPPORTED_EXTENSIONS, _FAMILY_ROOTS, _SYSTEM_DIRS
import phone_views


class SearchBusy(Exception):
    pass


class ReadSnapshot:
    """A Catalog-shaped snapshot. Close the read transaction before running any model."""
    def __init__(self, data_dir, db):
        self.data_dir = Path(data_dir)
        self.thumbs = self.data_dir / "thumbs"
        self._photos = []
        self._faces = defaultdict(list)
        self._people = defaultdict(set)
        self._manual = defaultdict(set)
        self._rejected = defaultdict(list)
        allowed = set()
        db.execute("BEGIN")
        rows = db.execute(f"""
            SELECT p.*, {phone_views._category(db)} AS category FROM photos p
            JOIN sources s ON s.root=p.root WHERE p.kind='photo' AND {phone_views.visible(db)}
            ORDER BY p.taken DESC, p.id DESC""")
        for row in rows:
            path, root = Path(row["path"]), Path(row["root"])
            if (not path.is_absolute() or len(path.drive) > 2 or ".." in path.parts
                    or path.suffix.lower() not in SUPPORTED_EXTENSIONS or not path.is_relative_to(root)
                    or path.is_relative_to(self.data_dir) or not re.fullmatch("[0-9a-f]{64}",row["sha256"])
                    or any(path.is_relative_to(private) for private in _FAMILY_ROOTS)
                    or any(part.casefold() in _SYSTEM_DIRS for part in path.parts)):
                continue
            self._photos.append(dict(row, thumb=str(self.thumbs / (row["sha256"] + ".jpg")),
                                     manual=row["correction"] is not None))
            allowed.add(row["id"])
        columns = {r[1] for r in db.execute("PRAGMA table_info(faces)")}
        auto = "automatic" if "automatic" in columns else "0 AS automatic"
        for row in db.execute(f"SELECT photo_id, name, x, y, w, h, {auto} FROM faces ORDER BY photo_id,position"):
            pk = row["photo_id"]
            if pk in allowed:
                face = {k: row[k] for k in ("name","x","y","w","h")}
                face["automatic"] = row["automatic"] == 1
                self._faces[pk].append(face)
                self._people[row["name"]].add(pk)
                if not face["automatic"]:
                    self._manual[row["name"]].add(pk)
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='face_rejections'").fetchone():
            for row in db.execute("SELECT photo_id, name, x, y, w, h FROM face_rejections"):
                pk = row["photo_id"]
                if pk in allowed:
                    self._rejected[pk].append({k: row[k] for k in ("name","x","y","w","h")})
        self.allowed = allowed

    def items(self):
        return self._photos

    def people(self):
        return dict(self._people)

    def faces(self, photo_id):
        return self._faces.get(photo_id, [])

    def manual_people(self):
        return dict(self._manual)

    def rejections(self, photo_id):
        return self._rejected.get(photo_id, [])


def _run_plan(raw, snapshot, engine):
    from search import plan
    return plan(raw, snapshot.items(), snapshot.people()).evaluate(engine, snapshot)


# No queue of full-catalog copies, even if the user restarts a pairing during inference.
_GATE = threading.Lock()


class PersonalSearch:
    def __init__(self, data_dir):
        self.data_dir = data_dir
        self.engine = None

    def run(self, raw, connect):
        if not _GATE.acquire(blocking=False):
            raise SearchBusy()
        try:
            with closing(connect()) as db:
                snapshot = ReadSnapshot(self.data_dir, db)
            if not snapshot.items():
                return [], "当前图库没有可供检索的照片。", False
            if self.engine is None:
                from vision import Vision
                self.engine = Vision()
            result = _run_plan(raw, snapshot, self.engine)
            ids = [item["id"] for item in result.items if item["id"] in snapshot.allowed]
            note = "\n".join(s for s in (result.note, getattr(result, "hint", "")) if s)
            note = note.replace("「标记人物」", "电脑版「标记人物」")[:600]
            if re.search(r"[A-Za-z]:[/\\]|\\\\|(?:^|\s)/[A-Za-z]", note):
                note = "已按当前搜索条件筛选。"
            return ids, note, bool(result.inferred)
        finally:
            _GATE.release()
