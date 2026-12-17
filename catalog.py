"""Read-only indexing and explicit visibility, recovery and recycle operations."""
from __future__ import annotations

from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, wait
from contextlib import ExitStack, contextmanager
from datetime import datetime
import hashlib
from io import BytesIO
import os
from pathlib import Path
import secrets
import sqlite3
from stat import FILE_ATTRIBUTE_OFFLINE, FILE_ATTRIBUTE_REPARSE_POINT, S_ISDIR, S_ISREG
from tempfile import NamedTemporaryFile
from threading import Lock
from time import monotonic

from PIL import Image, ImageOps

try:
    from pillow_heif import register_heif_opener
except ImportError:
    pass  # A missing codec is reported per HEIF file like any other decode error.
else:
    register_heif_opener()


SUPPORTED_EXTENSIONS = frozenset({
    ".jpg", ".jpeg", ".jpe", ".jfif", ".png", ".bmp", ".tif", ".tiff",
    ".gif", ".webp", ".avif", ".heif", ".heic", ".hif",
})
VIDEO_EXTENSIONS = frozenset(
    ".mp4 .mov .m4v .avi .mkv .3gp .webm .mts .m2ts .mpg .mpeg .wmv .flv".split()
)
_MEDIA_EXTENSIONS = SUPPORTED_EXTENSIONS | VIDEO_EXTENSIONS
_HOLD = ".拾光待恢复"
from project_paths import PROJECT
_FAMILY_ROOTS = {PROJECT/"FamilyBackup", PROJECT/"FamilyData"}
_SYSTEM_DIRS = {"$recycle.bin", "system volume information", "recycler", _HOLD}
_BUFFER_LIMIT = 32 * 1024 * 1024
_READ_WINDOW = 3

_SCHEMA = """
CREATE TABLE IF NOT EXISTS sources (root TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS photos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    root TEXT NOT NULL REFERENCES sources(root) ON DELETE CASCADE,
    path TEXT NOT NULL UNIQUE,
    taken TEXT NOT NULL, taken_source TEXT NOT NULL DEFAULT 'unknown',
    kind TEXT NOT NULL DEFAULT 'photo', duration REAL NOT NULL DEFAULT 0,
    latitude REAL, longitude REAL, gps_checked INTEGER NOT NULL DEFAULT 0,
    width INTEGER NOT NULL, height INTEGER NOT NULL,
    size INTEGER NOT NULL, mtime_ns INTEGER NOT NULL,
    sha256 TEXT NOT NULL,
    predicted TEXT NOT NULL, score REAL NOT NULL, vector BLOB NOT NULL,
    correction TEXT
);
CREATE INDEX IF NOT EXISTS by_root ON photos(root);
CREATE INDEX IF NOT EXISTS by_hash ON photos(sha256);
CREATE INDEX IF NOT EXISTS by_taken ON photos(taken DESC, id DESC);
CREATE TABLE IF NOT EXISTS albums (name TEXT NOT NULL PRIMARY KEY);
CREATE TABLE IF NOT EXISTS album_photos (
    name TEXT NOT NULL REFERENCES albums(name) ON DELETE CASCADE,
    photo_id INTEGER NOT NULL REFERENCES photos(id) ON DELETE CASCADE,
    PRIMARY KEY (name, photo_id)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS albums_by_photo ON album_photos(photo_id);
CREATE TABLE IF NOT EXISTS faces (
    photo_id INTEGER NOT NULL REFERENCES photos(id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    name TEXT NOT NULL CHECK(length(trim(name)) BETWEEN 1 AND 32),
    x REAL NOT NULL, y REAL NOT NULL, w REAL NOT NULL, h REAL NOT NULL,
    automatic INTEGER NOT NULL DEFAULT 0 CHECK(automatic IN (0,1)),
    CHECK(x >= 0 AND y >= 0 AND x < 1 AND y < 1 AND w > 0 AND h > 0
          AND x + w <= 1 AND y + h <= 1),
    PRIMARY KEY (photo_id, position)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS faces_by_name ON faces(name, photo_id);
CREATE TABLE IF NOT EXISTS ai_decisions (
    photo_id INTEGER PRIMARY KEY REFERENCES photos(id) ON DELETE CASCADE,
    predicted TEXT NOT NULL, margin REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS quarantine_folders (
    root TEXT PRIMARY KEY, folder_key TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS hidden_photos (
    photo_id INTEGER PRIMARY KEY REFERENCES photos(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS quarantine (
    photo_id INTEGER PRIMARY KEY REFERENCES photos(id) ON DELETE RESTRICT,
    quarantine_path TEXT NOT NULL UNIQUE, file_key TEXT NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('moving','held','restoring'))
);
CREATE TRIGGER IF NOT EXISTS protect_quarantine BEFORE UPDATE ON photos
WHEN EXISTS (SELECT 1 FROM quarantine WHERE photo_id=OLD.id)
BEGIN SELECT RAISE(ABORT, '待恢复的照片不能被修改'); END;
"""

# This script runs after upgrading legacy faces tables. Only user-confirmed,
# visible sources can support an automatic label on another photo.
_FACE_SCHEMA = """
CREATE TABLE IF NOT EXISTS face_rejections (
    photo_id INTEGER NOT NULL REFERENCES photos(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    x REAL NOT NULL, y REAL NOT NULL, w REAL NOT NULL, h REAL NOT NULL,
    PRIMARY KEY (photo_id, name, x, y, w, h)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS face_cache (
    photo_id INTEGER PRIMARY KEY REFERENCES photos(id) ON DELETE CASCADE,
    version INTEGER NOT NULL, features BLOB NOT NULL, compared TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS face_revision (
    id INTEGER PRIMARY KEY, rev INTEGER NOT NULL
);
INSERT OR IGNORE INTO face_revision(id,rev) VALUES(1,0);
CREATE INDEX IF NOT EXISTS manual_faces_by_name ON faces(name,photo_id) WHERE automatic=0;
CREATE VIEW IF NOT EXISTS visible_manual_faces AS
    SELECT f.photo_id,f.name FROM faces f JOIN photos p ON p.id=f.photo_id
    WHERE f.automatic=0 AND f.photo_id NOT IN (SELECT photo_id FROM hidden_photos)
      AND f.photo_id NOT IN (SELECT photo_id FROM quarantine);
CREATE TRIGGER IF NOT EXISTS manual_face_added AFTER INSERT ON faces
WHEN NEW.automatic=0
BEGIN
    UPDATE face_revision SET rev=rev+1 WHERE id=1;
END;
CREATE TRIGGER IF NOT EXISTS manual_face_removed AFTER DELETE ON faces
WHEN OLD.automatic=0
BEGIN
    UPDATE face_revision SET rev=rev+1 WHERE id=1;
    DELETE FROM faces WHERE automatic=1 AND name=OLD.name
        AND NOT EXISTS (SELECT 1 FROM visible_manual_faces WHERE name=OLD.name);
END;
CREATE TRIGGER IF NOT EXISTS manual_face_updated
AFTER UPDATE OF name,photo_id,x,y,w,h,automatic ON faces
WHEN OLD.automatic=0 OR NEW.automatic=0
BEGIN
    UPDATE face_revision SET rev=rev+1 WHERE id=1;
    DELETE FROM faces WHERE automatic=1 AND name=OLD.name
        AND NOT EXISTS (SELECT 1 FROM visible_manual_faces WHERE name=OLD.name);
END;
"""

# Hiding and quarantine have identical effects on the reference set. Revoke
# inherited labels in the same transaction, including those on hidden photos.
for _visibility in ("hidden_photos", "quarantine"):
    _FACE_SCHEMA += f"""
    CREATE TRIGGER IF NOT EXISTS manual_hide_{_visibility} AFTER INSERT ON {_visibility}
    WHEN EXISTS (SELECT 1 FROM faces WHERE photo_id=NEW.photo_id AND automatic=0)
    BEGIN
        UPDATE face_revision SET rev=rev+1 WHERE id=1;
        DELETE FROM faces WHERE automatic=1 AND name IN (
            SELECT f.name FROM faces f
            WHERE f.photo_id=NEW.photo_id AND f.automatic=0
              AND NOT EXISTS (SELECT 1 FROM visible_manual_faces v WHERE v.name=f.name)
        );
    END;
    CREATE TRIGGER IF NOT EXISTS manual_unhide_{_visibility} AFTER DELETE ON {_visibility}
    WHEN EXISTS (SELECT 1 FROM faces WHERE photo_id=OLD.photo_id AND automatic=0)
    BEGIN
        UPDATE face_revision SET rev=rev+1 WHERE id=1;
    END;
    """


def _capture_time(exif, mtime: float) -> tuple[str, str]:
    # DateTimeOriginal may live inside the EXIF sub-IFD or in the main IFD.
    try:
        details = exif.get_ifd(34665) if 34665 in exif else {}
    except (ValueError, TypeError, OSError, SyntaxError, KeyError):
        details = {}
    for value in (details.get(36867), exif.get(36867),
                  details.get(36868), exif.get(36868), exif.get(306)):
        if isinstance(value, bytes):
            value = value.decode("ascii", errors="ignore")
        if isinstance(value, str):
            try:
                date = datetime.strptime(value[:19], "%Y:%m:%d %H:%M:%S")
                return date.isoformat(sep=" "), "exif"
            except ValueError:
                continue
    return datetime.fromtimestamp(mtime).isoformat(sep=" ", timespec="seconds"), "mtime"


def _gps_coordinates(exif):
    """Read the GPS IFD as signed decimal degrees. Reject incomplete or invalid pairs."""
    def degrees(parts, ref, directions, maximum):
        if isinstance(ref, bytes):
            ref = ref.decode("ascii")
        ref = ref.strip(" \x00").upper()
        if ref not in tuple(directions) or not isinstance(parts, (tuple, list)):
            raise ValueError
        deg, minutes, seconds = map(float, parts)
        if not (0 <= deg <= maximum and 0 <= minutes < 60 and 0 <= seconds < 60):
            raise ValueError
        value = deg + minutes / 60 + seconds / 3600
        if value > maximum:
            raise ValueError
        return -value if ref == directions[1] else value

    if 34853 not in exif:
        return None, None
    try:
        gps = exif.get_ifd(34853)
        lat = degrees(gps[2], gps[1], "NS", 90)
        lon = degrees(gps[4], gps[3], "EW", 180)
        return lat, lon
    except (ArithmeticError, AttributeError, LookupError, OSError, SyntaxError, TypeError, ValueError):
        return None, None


def _decode(file, mtime, *, include_gps=False):
    with Image.open(file) as original:
        exif = original.getexif()
        taken, taken_source = _capture_time(exif, mtime)
        coordinates = _gps_coordinates(exif) if include_gps else ()
        width, height = original.size
        if exif.get(274) in (5, 6, 7, 8):
            width, height = height, width
        # JPEG decoders can reduce resolution before allocating the full image.
        original.draft("RGB", (1024, 1024))
        image = ImageOps.exif_transpose(original)
        if image.has_transparency_data:
            rgba = image.convert("RGBA")
            rgb = Image.new("RGB", image.size, "white")
            rgb.paste(rgba, mask=rgba.getchannel("A"))
        else:
            rgb = image.convert("RGB")
    return rgb, taken, width, height, taken_source, *coordinates


def _save_preview(image, target: Path):
    image.thumbnail((512, 512), Image.Resampling.LANCZOS)
    with NamedTemporaryFile(dir=target.parent, suffix=".tmp", delete=False) as tmp:
        temporary = Path(tmp.name)
    try:
        image.save(temporary, "JPEG", quality=87)
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)


def _digest(file, cancelled, buffer=None):
    digest = hashlib.sha256()
    while not cancelled():
        chunk = file.read(2 * 1024 * 1024)
        if not chunk:
            return digest.hexdigest()
        digest.update(chunk)
        if buffer is not None:
            if buffer.tell() + len(chunk) > _BUFFER_LIMIT:
                raise OSError("读取时文件变大，请稍后重新扫描")
            buffer.write(chunk)
    return None


def _read_photo(path):
    """Worker task: read one bounded file only. All callbacks run on the scan thread."""
    info = path.stat(follow_symlinks=False)
    if not S_ISREG(info.st_mode) or getattr(info, "st_file_attributes", 0) & (
            FILE_ATTRIBUTE_REPARSE_POINT | FILE_ATTRIBUTE_OFFLINE):
        raise OSError("照片已移走或不在本地")
    if info.st_size > _BUFFER_LIMIT:
        return None
    with path.open("rb") as file:
        data = file.read(info.st_size)
    if len(data) != info.st_size:
        raise OSError("读取时文件发生变化，请稍后重新扫描")
    return info, BytesIO(data)


def _check_local(path):
    """Check every component before opening anything for a possible rename."""
    if os.name != "nt" or not path.is_absolute() or len(path.drive) != 2:
        raise ValueError("仅支持本机 Windows 磁盘上的照片")
    current = Path(path.anchor)
    info = current.lstat()
    for part in path.parts[1:]:
        if part == ".." or ":" in part or part.endswith((" ", ".")) or Path(part).is_reserved():
            raise ValueError("照片路径无效")
        current /= part
        info = current.lstat()
        if info.st_file_attributes & (FILE_ATTRIBUTE_REPARSE_POINT | FILE_ATTRIBUTE_OFFLINE):
            raise ValueError("不能处理链接、重解析点或离线文件")
    return info


def _file_key(info):
    if not info.st_ino:
        raise ValueError("该磁盘不支持安全校验文件身份")
    return f"{info.st_dev}:{info.st_ino}"


def _open_verified(path, row, *, moving):
    """Lock content and identity from the SHA-256 check through rename/commit."""
    import ctypes
    from ctypes import wintypes
    import msvcrt

    before = _check_local(path)
    if not S_ISREG(before.st_mode) or before.st_nlink != 1:
        raise ValueError("无法处理硬链接或非常规照片")
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateFileW
    create.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                       wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    create.restype = wintypes.HANDLE
    # GENERIC_READ, plus DELETE access only for a rename. Share read access only.
    access = 0x80000000 | (0x10000 if moving else 0)
    handle = create(str(path), access, 1, None, 3, 0x00200000, None)
    if handle == wintypes.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
    except BaseException:
        kernel.CloseHandle(wintypes.HANDLE(handle))
        raise
    file = os.fdopen(fd, "rb")
    try:
        current = os.fstat(fd)
        if (not os.path.samestat(before, current) or current.st_nlink != 1
                or not os.path.samestat(current, _check_local(path))
                or current.st_size != row["size"] or current.st_mtime_ns != row["mtime_ns"]
                or hashlib.file_digest(file, "sha256").hexdigest() != row["sha256"]):
            raise ValueError(f"照片已变更，未移动：{path.name}")
        return file
    except BaseException:
        file.close()
        raise


def _rename_locked(file, target):
    """Same-volume rename by verified Windows handle. The replace flag stays zero."""
    import ctypes
    from ctypes import wintypes
    import msvcrt

    encoded = str(target).encode("utf-16-le")

    class RenameInfo(ctypes.Structure):
        _fields_ = [("flags", wintypes.DWORD), ("root", wintypes.HANDLE),
                    ("length", wintypes.DWORD), ("name", ctypes.c_byte * (len(encoded) + 2))]

    info = RenameInfo()
    info.length = len(encoded)
    ctypes.memmove(ctypes.addressof(info) + RenameInfo.name.offset, encoded, len(encoded))
    rename = ctypes.WinDLL("kernel32", use_last_error=True).SetFileInformationByHandle
    rename.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    rename.restype = wintypes.BOOL
    if not rename(msvcrt.get_osfhandle(file.fileno()), 3, ctypes.byref(info), ctypes.sizeof(info)):
        raise ctypes.WinError(ctypes.get_last_error())


class Catalog:
    """Each call uses a separate connection so the UI can read during a scan."""

    def __init__(self, data_dir: Path):
        self.data_dir = Path(data_dir).resolve()
        self.thumbs = self.data_dir / "thumbs"
        self.thumbs.mkdir(parents=True, exist_ok=True)
        self.database = self.data_dir / "catalog.sqlite3"
        self._writer = Lock()
        with self._connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(_SCHEMA)
            columns = {r["name"] for r in db.execute("PRAGMA table_info(photos)")}
            if "taken_source" not in columns:
                db.execute("ALTER TABLE photos ADD COLUMN taken_source TEXT NOT NULL DEFAULT 'unknown'")
            if "kind" not in columns:
                db.execute("ALTER TABLE photos ADD COLUMN kind TEXT NOT NULL DEFAULT 'photo'")
            if "duration" not in columns:
                db.execute("ALTER TABLE photos ADD COLUMN duration REAL NOT NULL DEFAULT 0")
            if "latitude" not in columns:
                db.execute("ALTER TABLE photos ADD COLUMN latitude REAL")
            if "longitude" not in columns:
                db.execute("ALTER TABLE photos ADD COLUMN longitude REAL")
            if "gps_checked" not in columns:
                db.execute("ALTER TABLE photos ADD COLUMN gps_checked INTEGER NOT NULL DEFAULT 0")
            if "automatic" not in {r["name"] for r in db.execute("PRAGMA table_info(faces)")}:
                db.execute("ALTER TABLE faces ADD COLUMN automatic INTEGER NOT NULL DEFAULT 0 "
                           "CHECK(automatic IN (0,1))")
            db.executescript(_FACE_SCHEMA)

    @contextmanager
    def _connect(self):
        db = sqlite3.connect(self.database, timeout=10)
        try:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA synchronous=NORMAL")
            with db:
                yield db
        finally:
            db.close()

    def roots(self) -> list[str]:
        with self._connect() as db:
            return [row[0] for row in db.execute("SELECT root FROM sources ORDER BY root")]

    def _preview(self, digest: str) -> Path:
        if len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
            raise ValueError("索引中的图片摘要无效")
        return self.thumbs / (digest + ".jpg")

    def items(self) -> list[dict]:
        return self._list_photos(False)

    def quarantined(self) -> list[dict]:
        return self._list_photos(True)

    def hidden(self) -> list[dict]:
        return self._list_photos(False, True)

    def _list_photos(self, held, hidden=False):
        sql = """
            SELECT p.id, p.path, p.root, p.taken, p.taken_source, p.width, p.height, p.size, p.mtime_ns,
                   COALESCE(a.predicted,p.predicted) AS predicted, p.score, p.sha256, p.vector, p.kind, p.duration,
                   a.photo_id IS NOT NULL AS reviewed, p.predicted AS initial,
                   p.latitude, p.longitude,
                   COALESCE(p.correction,a.predicted,p.predicted) AS category,
                   p.correction IS NOT NULL AS manual, d.sha256 IS NOT NULL AS duplicate,
                   q.quarantine_path, q.state AS quarantine_state
            FROM photos p LEFT JOIN (
                SELECT sha256 FROM photos WHERE id NOT IN (SELECT photo_id FROM quarantine)
                    AND id NOT IN (SELECT photo_id FROM hidden_photos)
                GROUP BY sha256 HAVING COUNT(*) > 1
            ) d ON p.sha256 = d.sha256
            LEFT JOIN quarantine q ON q.photo_id=p.id
            LEFT JOIN hidden_photos h ON h.photo_id=p.id
            LEFT JOIN ai_decisions a ON a.photo_id=p.id
            WHERE (q.photo_id IS NOT NULL)=? AND (h.photo_id IS NOT NULL)=?
            ORDER BY p.taken DESC, p.id DESC
        """
        with self._connect() as db:
            return [
                dict(row, thumb=str(self._preview(row["sha256"])),
                     manual=bool(row["manual"]), duplicate=bool(row["duplicate"]))
                for row in db.execute(sql, (held, hidden))
            ]

    def set_hidden(self, ids, hide):
        """Change only library visibility. All original associations remain intact."""
        if not ids or any(type(i) is not int or i <= 0 for i in ids):
            raise ValueError("请先勾选照片")
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            for pk in set(ids):
                row = db.execute("""SELECT id FROM photos WHERE id=? AND kind='photo'
                        AND id NOT IN (SELECT photo_id FROM quarantine)""", (pk,)).fetchone()
                if not row:
                    raise ValueError("所选照片已变化，请刷新后再试")
                if hide:
                    db.execute("INSERT OR IGNORE INTO hidden_photos VALUES(?)", (pk,))
                else:
                    db.execute("DELETE FROM hidden_photos WHERE photo_id=?", (pk,))

    def recycle_one(self, item, *, hidden=False, keeper=None):
        """Only the exact indexed original can be handed to Windows, never a fallback unlink."""
        from recycle import recycle_photo
        with self._connect() as db, ExitStack() as protection:
            pk = item["id"]
            if keeper is not None:
                retained = db.execute("""SELECT * FROM photos WHERE id=? AND kind='photo'
                    AND id NOT IN (SELECT photo_id FROM quarantine)
                    AND id NOT IN (SELECT photo_id FROM hidden_photos)""", (keeper["id"],)).fetchone()
                if (not retained or pk==keeper["id"] or hidden or
                        any(retained[k]!=keeper[k] for k in ("path","root","sha256","size","mtime_ns"))):
                    raise ValueError("指定的保留照片已变更，本项跳过")
                keep_path=Path(retained["path"])
                if (not keep_path.is_relative_to(Path(retained["root"]))
                        or keep_path.suffix.lower() not in SUPPORTED_EXTENSIONS
                        or keep_path.is_relative_to(self.data_dir)):
                    raise ValueError("保留项不在照片来源内")
                # Hold the verified keeper open for the entire handoff to the shell.
                protection.enter_context(_open_verified(keep_path,retained,moving=False))
            row = db.execute("""SELECT * FROM photos WHERE id=? AND kind='photo'
                    AND id NOT IN (SELECT photo_id FROM quarantine)
                    AND (id IN (SELECT photo_id FROM hidden_photos))=?""", (pk, hidden)).fetchone()
            if not row or any(row[key] != item[key] for key in ("path", "root", "sha256", "size", "mtime_ns")):
                raise ValueError("选中的照片已经变化，请刷新后重新选择")
            path, root = Path(row["path"]), Path(row["root"])
            if (not path.is_relative_to(root) or path.is_relative_to(self.data_dir)
                    or path.suffix.lower() not in SUPPORTED_EXTENSIONS
                    or any(part.lower() in _SYSTEM_DIRS for part in path.parts)):
                raise ValueError("不在可操作的照片目录中")
            with _open_verified(path, row, moving=False) as source:
                verified = os.fstat(source.fileno())
                # Serialize the shell handoff with any final re-index commit.
                db.execute("BEGIN IMMEDIATE")
                if keeper is not None and not db.execute("""SELECT 1 FROM photos WHERE id=? AND sha256=?
                        AND id NOT IN (SELECT photo_id FROM quarantine)
                        AND id NOT IN (SELECT photo_id FROM hidden_photos)""",
                        (keeper["id"],keeper["sha256"])).fetchone():
                    raise ValueError("保留照片已变更，请重新检查")
                if not db.execute("""SELECT 1 FROM photos WHERE id=? AND path=? AND sha256=?
                        AND id NOT IN (SELECT photo_id FROM quarantine)
                        AND (id IN (SELECT photo_id FROM hidden_photos))=?""",
                        (pk, str(path), row["sha256"], hidden)).fetchone():
                    raise ValueError("照片状态已变化，请刷新后再试")
            current = _check_local(path)
            if (not os.path.samestat(current, verified) or current.st_nlink != 1
                    or current.st_size != verified.st_size or current.st_mtime_ns != verified.st_mtime_ns):
                raise ValueError("照片已变化，未送入回收站")
            recycle_photo(path)
            try:
                path.lstat()
            except FileNotFoundError:
                pass
            else:
                raise OSError("原位置仍有文件，请检查回收站")
            db.execute("DELETE FROM photos WHERE id=?", (pk,))
            db.commit()
            self._release_previews(db, [row["sha256"]])

    def quarantine(self, ids: list[int], keep_id: int) -> int:
        """Move only explicitly selected files. The keeper stays locked throughout."""
        if type(keep_id) is not int or keep_id <= 0 or keep_id in ids:
            raise ValueError("请选择一张不在移入列表中的保留照片")
        return self._transfer(ids, keep_id)

    def restore(self, ids: list[int]) -> int:
        return self._transfer(ids, None)

    def _hold_folder(self, db, root, create):
        folder = root / _HOLD
        marker = db.execute("SELECT folder_key FROM quarantine_folders WHERE root=?",
                            (str(root),)).fetchone()
        if not os.path.lexists(folder):
            if not create or db.execute("""
                SELECT 1 FROM quarantine q JOIN photos p ON q.photo_id=p.id WHERE p.root=?
            """, (str(root),)).fetchone():
                raise ValueError("待恢复目录缺失，请先检查来源磁盘")
            folder.mkdir()
            key = _file_key(_check_local(folder))
            db.execute("INSERT OR REPLACE INTO quarantine_folders VALUES(?,?)", (str(root), key))
            db.commit()
        else:
            info = _check_local(folder)
            if not S_ISDIR(info.st_mode) or not marker or marker[0] != _file_key(info):
                raise ValueError("待恢复目录与已有文件或文件夹冲突，请先检查来源目录")
        return folder

    def _transfer(self, ids, keep_id):
        if not ids or any(type(i) is not int or i <= 0 for i in ids):
            raise ValueError("请先勾选有效照片")
        selected = list(dict.fromkeys(ids))
        restoring = keep_id is None
        with self._writer, self._connect() as db, ExitStack() as handles:
            # Persist a recovery record BEFORE each filesystem change. Do not change
            # the original photo row or cascade away albums, people or corrections.
            db.execute("PRAGMA synchronous=FULL")
            plans = []
            for photo_id in ([keep_id] if not restoring else []) + selected:
                row = db.execute("""
                    SELECT p.*, q.quarantine_path, q.file_key, q.state FROM photos p
                    JOIN sources s ON s.root=p.root LEFT JOIN quarantine q ON q.photo_id=p.id
                    WHERE p.id=? AND p.kind='photo'
                    AND p.id NOT IN (SELECT photo_id FROM hidden_photos)
                """, (photo_id,)).fetchone()
                if not row or bool(row["state"]) != restoring:
                    raise ValueError("选中项不是可操作的在库照片，请刷新后重试")
                root, original = Path(row["root"]), Path(row["path"])
                if (not original.is_relative_to(root) or original.is_relative_to(self.data_dir)
                        or original.suffix.lower() not in SUPPORTED_EXTENSIONS or _HOLD in original.parts):
                    raise ValueError("照片不在有效的来源目录中")
                parent = _check_local(original.parent)
                if not S_ISDIR(parent.st_mode):
                    raise ValueError("照片原目录已变更")
                if photo_id == keep_id:
                    handles.enter_context(_open_verified(original, row, moving=False))
                    continue
                folder = self._hold_folder(db, root, create=not restoring)
                stored = (Path(row["quarantine_path"]) if restoring else
                          folder / f"{photo_id}-{secrets.token_hex(12)}{original.suffix}")
                if stored.parent != folder or stored.suffix.lower() != original.suffix.lower():
                    raise ValueError("待恢复记录中的路径无效")
                source, target = (stored, original) if restoring else (original, stored)
                # Interruption before an outbound rename, or after an inbound rename.
                already_back = (restoring and row["state"] in ("moving", "restoring")
                                and not os.path.lexists(stored) and os.path.lexists(original))
                if os.path.lexists(target) and not already_back:
                    raise ValueError(f"目标位置已有同名文件，未覆盖 {target.name}")
                if already_back:
                    source = original
                file = handles.enter_context(_open_verified(source, row, moving=not already_back))
                info = os.fstat(file.fileno())
                key = _file_key(info)
                if (restoring and key != row["file_key"]) or info.st_dev != target.parent.stat().st_dev:
                    raise ValueError("照片身份或所在磁盘已变更")
                plans.append((photo_id, source, target, file, key, already_back, root))

            completed = 0
            for photo_id, source, target, file, key, already_back, root in plans:
                self._hold_folder(db, root, create=False)
                _check_local(target.parent)
                if _file_key(_check_local(source)) != key or os.fstat(file.fileno()).st_nlink != 1:
                    raise ValueError("文件或链接状态已变更，请刷新后重试")
                if not already_back:
                    if restoring:
                        db.execute("UPDATE quarantine SET state='restoring' WHERE photo_id=?", (photo_id,))
                    else:
                        db.execute("INSERT INTO quarantine VALUES(?,?,?,'moving')", (photo_id, str(target), key))
                    db.commit()
                    _rename_locked(file, target)
                    if _file_key(_check_local(target)) != key:
                        raise ValueError("移动后校验失败，请检查待恢复列表")
                if restoring:
                    db.execute("DELETE FROM quarantine WHERE photo_id=?", (photo_id,))
                else:
                    db.execute("UPDATE quarantine SET state='held' WHERE photo_id=?", (photo_id,))
                db.commit()
                completed += 1
            return completed

    def set_category(self, id: int, category: str | None):
        self.set_categories([id], category)

    def set_categories(self, ids: list[int], category: str | None):
        """Apply or reset a whole selection atomically, even for very large selections."""
        if category is not None:
            category = category.strip()
            if not category:
                raise ValueError("分类名称不能为空")
        selected = dict.fromkeys(ids)
        with self._connect() as db:
            changed = db.executemany("UPDATE photos SET correction=? WHERE id=?",
                                     ((category, i) for i in selected))
            if changed.rowcount != len(selected):
                raise ValueError("部分照片已不在图库中，未修改分类，请刷新后重试")

    def albums(self) -> dict[str, set[int]]:
        with self._connect() as db:
            result = {}
            for name, photo_id in db.execute("""
                SELECT a.name, p.photo_id FROM albums a
                LEFT JOIN album_photos p ON p.name=a.name
                  AND p.photo_id NOT IN (SELECT photo_id FROM quarantine)
                  AND p.photo_id NOT IN (SELECT photo_id FROM hidden_photos) ORDER BY a.name
            """):
                members = result.setdefault(name, set())
                if photo_id is not None:
                    members.add(photo_id)
            return result

    def add_to_album(self, name: str, ids: list[int]):
        """Create an album if necessary. A stale selection must not create a partial album."""
        name = name.strip()
        if not name:
            raise ValueError("相册名称不能为空")
        with self._connect() as db:
            db.execute("INSERT INTO albums(name) VALUES(?) ON CONFLICT DO NOTHING", (name,))
            try:
                db.executemany(
                    "INSERT INTO album_photos(name, photo_id) VALUES(?,?) ON CONFLICT DO NOTHING",
                    ((name, i) for i in ids),
                )
            except sqlite3.IntegrityError as exc:
                raise ValueError("部分照片已不在图库中，未加入相册，请刷新后重试") from exc

    def remove_from_album(self, name: str, ids: list[int]):
        with self._connect() as db:
            db.executemany("DELETE FROM album_photos WHERE name=? AND photo_id=?",
                           ((name.strip(), i) for i in ids))

    def delete_album(self, name: str):
        with self._connect() as db:
            db.execute("DELETE FROM albums WHERE name=?", (name.strip(),))

    def set_faces(self, photo_id: int, faces: list[dict]):
        """Replace named rectangles in normalized, EXIF-oriented image coordinates."""
        rows = []
        faces = list(faces)
        for face in faces:
            name = face.get("name") if isinstance(face, dict) else None
            if not isinstance(name, str) or not 1 <= len(name.strip()) <= 32 or "\x00" in name:
                raise ValueError("人物姓名应为 1 至 32 个字符")
            coords = tuple(face.get(k) for k in ("x", "y", "w", "h"))
            if not all(type(v) in (float, int) and 0 <= v <= 1 for v in coords):
                raise ValueError("人脸框坐标应在 0 到 1 之间")
            x, y, w, h = coords
            if x >= 1 or y >= 1 or w <= 0 or h <= 0 or x + w > 1 or y + h > 1:
                raise ValueError("人脸框必须有宽度和高度，且不能超出照片边界")
            rows.append((name.strip(), x, y, w, h))
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM photos WHERE id=?", (photo_id,)).fetchone():
                raise ValueError("照片已不在图库中，请刷新后重试")
            old = db.execute("""
                SELECT position,name,x,y,w,h,automatic FROM faces
                WHERE photo_id=? ORDER BY position
            """, (photo_id,)).fetchall()
            positions = defaultdict(list)
            for record in old:
                positions[tuple(record[1:])].append(record[0])

            # Only an exact match to a stored automatic annotation can stay
            # automatic. Never let caller-supplied flags manufacture one.
            # Older clients omit the flag. Explicit False confirms a label.
            plan = []
            for face, rect in zip(faces, rows):
                auto = bool(positions[rect + (1,)]) and face.get("automatic") is not False
                matching = positions[rect + (int(auto),)]
                plan.append((rect, matching.pop() if matching else None))

            removed = {tuple(r[1:6]) for r in old}.difference(rows)
            db.executemany("INSERT OR IGNORE INTO face_rejections VALUES(?,?,?,?,?,?)",
                           ((photo_id, *rect) for rect in removed))
            db.executemany("""DELETE FROM face_rejections
                WHERE photo_id=? AND name=? AND x=? AND y=? AND w=? AND h=?""",
                           ((photo_id, *rect) for rect in rows))

            # Make room for the new ordering. Reuse existing rows so a reorder
            # does not change revision or revoke labels on other photos.
            # Add new sources BEFORE removing old ones for the same reason.
            offset = max(len(plan), old[-1][0] + 1 if old else 0)
            if old:
                db.execute("UPDATE faces SET position=position+? WHERE photo_id=?", (offset, photo_id))
            for position, (rect, existing) in enumerate(plan):
                if existing is None:
                    db.execute("""INSERT INTO faces(photo_id,position,name,x,y,w,h)
                                  VALUES(?,?,?,?,?,?,?)""", (photo_id, position, *rect))
                else:
                    db.execute("UPDATE faces SET position=? WHERE photo_id=? AND position=?",
                               (position, photo_id, existing + offset))
            db.execute("DELETE FROM faces WHERE photo_id=? AND position>=?", (photo_id, offset))
            db.execute("UPDATE face_cache SET compared='' WHERE photo_id=?", (photo_id,))

    def faces(self, photo_id: int) -> list[dict]:
        with self._connect() as db:
            result = []
            for row in db.execute(
                "SELECT name,x,y,w,h,automatic FROM faces WHERE photo_id=? ORDER BY position",
                (photo_id,),
            ):
                rect = dict(row)
                if rect.pop("automatic"):
                    rect["automatic"] = True
                result.append(rect)
            return result

    def rejections(self, photo_id: int) -> list[dict]:
        with self._connect() as db:
            return [dict(row) for row in db.execute(
                "SELECT name,x,y,w,h FROM face_rejections WHERE photo_id=? ORDER BY name,x,y,w,h",
                (photo_id,),
            )]

    def manual_people(self) -> dict[str, set[int]]:
        with self._connect() as db:
            result = {}
            for name, photo_id in db.execute("SELECT name,photo_id FROM visible_manual_faces ORDER BY name"):
                result.setdefault(name, set()).add(photo_id)
            return result

    def people(self) -> dict[str, set[int]]:
        with self._connect() as db:
            result = {}
            for name, photo_id in db.execute("""
                SELECT name, photo_id FROM faces
                WHERE photo_id NOT IN (SELECT photo_id FROM quarantine)
                  AND photo_id NOT IN (SELECT photo_id FROM hidden_photos) ORDER BY name
            """):
                result.setdefault(name, set()).add(photo_id)
            return result

    def _release_previews(self, db, digests):
        # The same bytes may still be indexed in another folder.
        for digest in digests:
            if not db.execute("SELECT 1 FROM photos WHERE sha256=? LIMIT 1", (digest,)).fetchone():
                try:
                    self._preview(digest).unlink(missing_ok=True)
                except OSError:
                    pass  # A preview in use by a viewer can be regenerated later.

    def forget(self, root):
        """Remove an index entry and its unreferenced previews. Never unlink a source file."""
        with self._writer, self._connect() as db:
            root = str(root)
            if not db.execute("SELECT 1 FROM sources WHERE root=?", (root,)).fetchone():
                # Windows may supply an 8.3 alias for the same source directory.
                root = str(Path(root).resolve())
            if db.execute("""
                SELECT 1 FROM quarantine q JOIN photos p ON q.photo_id=p.id WHERE p.root=?
            """, (root,)).fetchone():
                raise ValueError("该来源仍有待恢复照片，请先恢复后再移除来源")
            if db.execute("""
                SELECT 1 FROM hidden_photos h JOIN photos p ON h.photo_id=p.id WHERE p.root=?
            """, (root,)).fetchone():
                raise ValueError("该来源仍有小黑屋照片，请先移出小黑屋再移除来源")
            hashes = {r[0] for r in db.execute("SELECT sha256 FROM photos WHERE root=?", (root,))}
            db.execute("DELETE FROM sources WHERE root=?", (root,))
            db.commit()
            self._release_previews(db, hashes)

    def _files(self, folder, cancelled, on_error, limit, counting):
        paths = []
        pending = [folder]
        next_update = monotonic() + 0.2
        if counting:
            counting(0)
        while pending and not cancelled():
            base = pending.pop()
            dirs, files = [], []
            try:
                with os.scandir(base) as entries:
                    for entry in entries:
                        if cancelled():
                            return paths
                        if counting and monotonic() >= next_update:
                            found = len(paths) + len(files)
                            counting(min(found, limit) if limit else found)
                            next_update = monotonic() + 0.2
                        if entry.name.casefold() in _SYSTEM_DIRS:
                            continue
                        try:
                            info = entry.stat(follow_symlinks=False)
                        except OSError as exc:
                            on_error(exc)
                            continue
                        # Skip junctions, symlinks and cloud-only placeholders.
                        if getattr(info, "st_file_attributes", 0) & (
                                FILE_ATTRIBUTE_REPARSE_POINT | FILE_ATTRIBUTE_OFFLINE):
                            continue
                        path = base / entry.name
                        if S_ISDIR(info.st_mode) and path != self.data_dir and path not in _FAMILY_ROOTS:
                            dirs.append(path)
                        elif S_ISREG(info.st_mode) and path.suffix.lower() in _MEDIA_EXTENSIONS:
                            files.append(path)
            except OSError as exc:
                on_error(exc)
                continue
            pending.extend(sorted(dirs, reverse=True))
            paths.extend(sorted(files)[:limit - len(paths) if limit else None])
            if len(paths) == limit:
                break
        if counting:
            counting(len(paths))
        return paths

    def _index_one(self, db, root, path, old, classify, cancelled, prefetched=None):
        stat, prepared = prefetched if prefetched is not None else (path.stat(), None)
        is_video = path.suffix.lower() in VIDEO_EXTENSIONS
        kind = "video" if is_video else "photo"
        if (old and old["size"] == stat.st_size and old["mtime_ns"] == stat.st_mtime_ns
                and (is_video or self._preview(old["sha256"]).is_file())):
            if not is_video and not old["gps_checked"]:
                # Upgrade old indexes by reading only EXIF, keeping all existing annotations.
                with path.open("rb") as file, Image.open(file) as photo:
                    latitude, longitude = _gps_coordinates(photo.getexif())
                if cancelled():
                    return None
                after = path.stat()
                if (stat.st_size, stat.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                    raise OSError("读取时文件发生变化，请稍后重新扫描")
                with db:
                    db.execute("""
                        UPDATE photos SET latitude=?, longitude=?, gps_checked=1 WHERE id=?
                    """, (latitude, longitude, old["id"]))
            return "skipped"

        if is_video:
            # Video IDs here are cache keys only. Video is excluded from the
            # duplicate tool, so no need to stream hours of footage to hash it.
            key = f"video:{path}:{stat.st_size}:{stat.st_mtime_ns}"
            digest = hashlib.sha256(key.encode("utf8","surrogatepass")).hexdigest()
            # Metadata-only video listing. Never open or probe the video.
            image, duration, width, height = None, 0.0, 0, 0
            latitude = longitude = None
            taken, taken_source = _capture_time({}, stat.st_mtime)
            predicted, score, vector = "视频", 0.0, b""
        else:
            with (prepared if prepared is not None else path.open("rb")) as file, BytesIO() as memory:
                # Hash in chunks, then decode common photo sizes from the same bytes.
                buffer = memory if prepared is None and stat.st_size <= _BUFFER_LIMIT else None
                digest = _digest(file, cancelled, buffer)
                if digest is None:
                    return None
                source = buffer if buffer is not None else file
                source.seek(0)
                image, taken, width, height, taken_source, latitude, longitude = _decode(
                    source, stat.st_mtime, include_gps=True
                )
            duration = 0.0
            cached = db.execute(
                "SELECT predicted, score, vector FROM photos WHERE sha256=? AND kind='photo' LIMIT 1",
                (digest,),
            ).fetchone()
            predicted, score, vector = classify(image) if cached is None else cached

        if cancelled():
            return None
        after = path.stat()
        if (stat.st_size, stat.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            raise OSError("读取时文件发生变化，请稍后重新扫描")
        preview = self._preview(digest)
        if image is not None and not preview.is_file():
            try:
                _save_preview(image, preview)
            except (OSError, ValueError):
                if not is_video:
                    raise
        # Commit one photo at a time so cancellation preserves completed work.
        with db:
            if old:
                db.execute("BEGIN IMMEDIATE")
                if not db.execute("SELECT 1 FROM photos WHERE id=?", (old["id"],)).fetchone():
                    return "skipped"  # Recycled by explicit selection during this scan.
            # A replacement gets a fresh identity, clearing old album memberships
            # and preventing stale UI selections from affecting the new photo.
            db.execute("DELETE FROM photos WHERE path=? AND sha256<>?", (str(path), digest))
            db.execute("""
                INSERT INTO photos(root,path,taken,width,height,size,mtime_ns,
                                   sha256,predicted,score,vector,taken_source,kind,duration,
                                   latitude,longitude,gps_checked)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(path) DO UPDATE SET
                    taken=excluded.taken, taken_source=excluded.taken_source,
                    kind=excluded.kind, duration=excluded.duration,
                    latitude=excluded.latitude, longitude=excluded.longitude,
                    gps_checked=excluded.gps_checked,
                    width=excluded.width, height=excluded.height,
                    size=excluded.size, mtime_ns=excluded.mtime_ns,
                    sha256=excluded.sha256, predicted=excluded.predicted,
                    score=excluded.score, vector=excluded.vector
            """, (root, str(path), taken, width, height, stat.st_size, stat.st_mtime_ns,
                  digest, str(predicted), float(score), bytes(vector), taken_source, kind, duration,
                  latitude, longitude, int(not is_video)))
        if old and old["sha256"] != digest:
            self._release_previews(db, [old["sha256"]])
        return "added"

    def scan(self, folder: Path, classify, progress, cancelled, limit=None, counting=None,
             prefetch=False) -> dict:
        """Index an authorized source. A limited or interrupted scan never prunes old rows."""
        folder = Path(folder).resolve()
        if not folder.is_dir():
            raise ValueError("找不到照片文件夹，请检查磁盘是否已连接")
        if folder.is_relative_to(self.data_dir):
            raise ValueError("请选择照片文件夹，不能扫描相册自己的缓存")
        if any(folder.is_relative_to(private) for private in _FAMILY_ROOTS):
            raise ValueError("家庭空间的独立备份不加入个人图库")
        if _HOLD in folder.parts:
            raise ValueError("不能扫描待恢复目录")
        if limit is not None and (not isinstance(limit, int) or limit < 1):
            raise ValueError("试扫数量必须大于零")
        result = dict(done=0, total=0, failed=0, added=0, skipped=0, removed=0,
                      cancelled=False, errors=[])

        def report_error(path, exc):
            result["failed"] += 1
            if len(result["errors"]) < 20:
                result["errors"].append(f"{path} · {exc}")

        with self._writer, self._connect() as db, ExitStack() as resources:
            root = str(folder)
            for row in db.execute("SELECT root FROM sources"):
                other = Path(row[0])
                if folder == other:
                    root = row[0]
                    folder = other
                elif folder.is_relative_to(other) or other.is_relative_to(folder):
                    raise ValueError(f"与已添加的来源重叠，请重新扫描已有来源或选择其他文件夹。\n{other}")
            paths = self._files(folder, cancelled, lambda e: report_error(e.filename, e), limit, counting)
            reserved = {Path(row[0]) for row in db.execute("""
                SELECT p.path FROM photos p JOIN quarantine q ON q.photo_id=p.id WHERE p.root=?
            """, (root,))}
            if reserved:
                for conflict in reserved.intersection(paths):
                    report_error(conflict, "待恢复照片的原位置已有同名文件，请检查后恢复")
                paths = [path for path in paths if path not in reserved]
            paths.sort(key=lambda path: path.suffix.lower() not in VIDEO_EXTENSIONS)
            result["total"] = len(paths)
            if cancelled():
                result["cancelled"] = True
                return result
            with db:
                db.execute("INSERT OR IGNORE INTO sources(root) VALUES(?)", (root,))
            old = {row["path"]: row for row in db.execute(
                """SELECT id,path,size,mtime_ns,sha256,gps_checked FROM photos WHERE root=?
                   AND id NOT IN (SELECT photo_id FROM quarantine)""", (root,)
            )}
            progress(0, len(paths), result["failed"])
            pool = None
            pending = {}
            if prefetch and limit is None:
                pool = ThreadPoolExecutor(max_workers=_READ_WINDOW, thread_name_prefix="AlbumRead")
                resources.callback(pool.shutdown, wait=True, cancel_futures=True)
            for index, path in enumerate(paths):
                if cancelled():
                    result["cancelled"] = True
                    break
                # Keep only the current and next two photos in flight (at most 96 MiB).
                # Stop at every existing row and video so neither ever enters a worker.
                if pool is not None:
                    for j in range(index, min(index + _READ_WINDOW, len(paths))):
                        if j in pending:
                            continue
                        candidate = paths[j]
                        if candidate.suffix.lower() in VIDEO_EXTENSIONS or str(candidate) in old:
                            break
                        if cancelled():
                            result["cancelled"] = True
                            break
                        pending[j] = pool.submit(_read_photo, candidate)
                    if result["cancelled"]:
                        break
                previous = old.pop(str(path), None)
                job = pending.pop(index, None)
                try:
                    if previous and not db.execute("SELECT 1 FROM photos WHERE id=?",
                                                   (previous["id"],)).fetchone():
                        result["skipped"] += 1
                        result["done"] += 1
                        progress(result["done"], len(paths), result["failed"])
                        continue
                    if job is not None:
                        while not job.done() and not cancelled():
                            wait((job,), timeout=0.1)
                        if cancelled():
                            result["cancelled"] = True
                            break
                    key = self._index_one(db, root, path, previous, classify, cancelled,
                                          job.result() if job is not None else None)
                    if key is None:
                        result["cancelled"] = True
                        break
                    result[key] += 1
                except sqlite3.Error:
                    raise
                except FileNotFoundError as exc:
                    if previous and not db.execute("SELECT 1 FROM photos WHERE id=?",
                                                   (previous["id"],)).fetchone():
                        result["skipped"] += 1
                    else:
                        report_error(path, exc)
                except Exception as exc:
                    report_error(path, exc)
                result["done"] += 1
                progress(result["done"], len(paths), result["failed"])
            result["cancelled"] |= bool(cancelled())
            if (old and limit is None and not result["cancelled"] and not result["failed"]
                    and folder.is_dir()):
                with db:
                    db.executemany("DELETE FROM photos WHERE id=?", ((r["id"],) for r in old.values()))
                result["removed"] = len(old)
                self._release_previews(db, {r["sha256"] for r in old.values()})
        return result
