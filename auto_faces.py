"""Incremental face index for the local album. Inference only uses manual examples."""
from collections import defaultdict
from threading import Event

from PIL import Image
from PySide6.QtCore import QThread, Signal

from auto_match import decode_faces, encode_faces, match_faces
from face_match import embeddings, select_reference
from person_search import reference_vectors, _original, _reference_crop


VERSION = 1
VISIBLE = """p.kind='photo' AND p.id NOT IN (SELECT photo_id FROM quarantine)
             AND p.id NOT IN (SELECT photo_id FROM hidden_photos)"""
BATCH = 24


def _revision(db):
    return db.execute("SELECT rev FROM face_revision WHERE id=1").fetchone()[0]


def _sources(catalog, db, stopped):
    groups = defaultdict(list)
    for row in db.execute("""SELECT m.name,p.id,p.path,p.sha256,p.size,p.mtime_ns
            FROM visible_manual_faces m JOIN photos p ON p.id=m.photo_id
            WHERE p.kind='photo' ORDER BY m.name, p.id DESC"""):
        groups[row["name"]].append(dict(row, thumb=str(catalog._preview(row["sha256"]))))
    refs = {}
    for name, photos in groups.items():
        if stopped():
            break
        vectors = reference_vectors(photos, name, catalog, stopped)
        if vectors:
            refs[name] = vectors
    return refs, len(groups)-len(refs)


def _load(db, row, catalog):
    cached = db.execute("SELECT features FROM face_cache WHERE photo_id=? AND version=?",
                        (row["id"], VERSION)).fetchone()
    if cached:
        try:
            return decode_faces(cached[0]), cached[0]
        except ValueError:
            pass
    with Image.open(catalog._preview(row["sha256"])) as image:
        found = embeddings(image)
    return found, encode_faces(found)


def _refine(row, features, refs):
    """Only revisit promising but uncertain preview faces. Verify original identity first."""
    indices = []
    for i,(box,vector) in enumerate(features):
        score = max(float(vector @ ref) for group in refs.values() for ref in group)
        if score >= .43 and (score < .60 or min(box[2:]) < .04):
            indices.append(i)
    verified = set()
    if not indices:
        return features, verified
    result = list(features)
    try:
        with _original(row) as full:
            for i in indices:
                box, preview = features[i]
                if min(full.width*box[2],full.height*box[3]) < 64:
                    continue
                crop, target = _reference_crop(full,dict(zip("xywh",box)))
                with crop:
                    vector = select_reference(embeddings(crop),target)
                if vector is not None and float(vector @ preview) >= .55:
                    result[i] = (box, vector)
                    verified.add(i)
    except (OSError, ValueError, Image.DecompressionBombError):
        pass
    return result, verified


def _commit(db, pending, rev, signature, refs):
    changed = 0
    with db:
        db.execute("BEGIN IMMEDIATE")
        if _revision(db) != rev:
            return None
        for pk, features, data, verified in pending:
            # Recheck access and all user decisions AFTER taking the write lock.
            if not db.execute("SELECT 1 FROM photos p WHERE p.id=? AND " + VISIBLE, (pk,)).fetchone():
                continue
            old = list(db.execute("SELECT * FROM faces WHERE photo_id=? ORDER BY position", (pk,)))
            manual = [dict(f) for f in old if not f["automatic"]]
            previous = [(f["name"],f["x"],f["y"],f["w"],f["h"]) for f in old if f["automatic"]]
            rejected = [dict(f) for f in db.execute("SELECT * FROM face_rejections WHERE photo_id=?", (pk,))]
            proposals = match_faces(features, refs, manual, rejected, verified_large=verified)
            fresh = [(f["name"],f["x"],f["y"],f["w"],f["h"]) for f in proposals]
            if previous != fresh:
                db.execute("DELETE FROM faces WHERE photo_id=? AND automatic=1", (pk,))
                start = max((r["position"] for r in manual),default=-1)+1
                db.executemany("""INSERT INTO faces(photo_id,position,name,x,y,w,h,automatic)
                                  VALUES(?,?,?,?,?,?,?,1)""",
                               [(pk, start+i, *f) for i,f in enumerate(fresh)])
                changed += len(fresh)-len(previous)
            db.execute("""INSERT INTO face_cache(photo_id,version,features,compared) VALUES(?,?,?,?)
                    ON CONFLICT(photo_id) DO UPDATE SET version=excluded.version,
                    features=excluded.features,compared=excluded.compared""",
                       (pk,VERSION,data,signature))
    return changed


def run_pass(catalog, stopped, report, *, only_ids=None):
    with catalog._connect() as db:
        db.execute("PRAGMA temp_store=MEMORY")
        rev = _revision(db)
        signature = f"match1/{rev}"
        if not db.execute("SELECT 1 FROM visible_manual_faces LIMIT 1").fetchone():
            return "empty"
        total = db.execute("SELECT count(*) FROM photos p WHERE "+VISIBLE).fetchone()[0]
        todo = list(db.execute("""SELECT p.id,p.sha256,p.size,p.path,p.mtime_ns FROM photos p
            LEFT JOIN face_cache c ON c.photo_id=p.id WHERE """ + VISIBLE + """
            AND (c.version IS NULL OR c.version<>? OR c.compared<>?)
            ORDER BY (c.version IS NOT NULL) DESC,
                (p.predicted IN ('人物肖像','亲子儿童','多人合影','美食饮品')) DESC,
                p.taken DESC,p.id DESC""",(VERSION,signature)))
        n = db.execute("SELECT count(*) FROM faces f JOIN photos p ON p.id=f.photo_id "
                       "WHERE f.automatic=1 AND " + VISIBLE).fetchone()[0]
        done = total-len(todo)
        if only_ids is not None:
            todo = [row for row in todo if row["id"] in only_ids]
            done,total = 0,len(todo)
        report(done,total,n,0)
        if not todo:
            return "done"
        refs, missing = _sources(catalog,db,stopped)
        if stopped():
            return "paused"
        if _revision(db) != rev:
            return "restart"
        if not refs:
            return "unreadable"
        if missing:
            signature += '/partial'
        failed = 0
        for i in range(0,len(todo),BATCH):
            pending = []
            for row in todo[i:i+BATCH]:
                if stopped():
                    break
                try:
                    faces, data = _load(db,row,catalog)
                    refined, verified = _refine(row,faces,refs)
                    # Keep the unmodified preview descriptors for future revisions.
                    pending.append((row["id"], refined, data, verified))
                except (OSError,Image.DecompressionBombError):
                    failed += 1
                done += 1
            if pending:
                delta = _commit(db,pending,rev,signature,refs)
                if delta is None:
                    return "restart"
                n += delta
            report(done,total,n,failed)
            if stopped():
                return "paused"
        return "partial" if missing or failed else "done"


class AutoFaces(QThread):
    progress = Signal(int,int,int,int)

    def __init__(self, catalog):
        super().__init__()
        self.catalog = catalog
        self.stop = Event()
        self.outcome = "error"
        self.message = ""

    def run(self):
        try:
            self.outcome = run_pass(self.catalog, self.stop.is_set, self.progress.emit)
        except Exception as exc:
            self.message = str(exc) or type(exc).__name__
