"""Bounded, disposable visual-feature cache. No filenames, original bytes or CLIP vectors."""
from dataclasses import dataclass
from hashlib import blake2s
from pathlib import Path
import re
import sqlite3
import struct

import numpy as np


VERSION = 1  # Increment for changes to extraction, thumbnail preprocessing or binary layout.
BATCH = 128
_FILENAME = "similar-features.sqlite3"
_DIGEST = re.compile("[a-f0-9]{64}")
_HEADER = struct.Struct("<QQdddd")
_SIZE = _HEADER.size + 144 * 4 + 64 * 3
_CHECKSUM = 8


@dataclass(slots=True)
class Visual:
    phash: int
    dhash: int
    ratio: float
    focus: float
    brightness: float
    exposure: float
    layout: np.ndarray
    color: np.ndarray


def _pack(key, visual):
    # Empty payloads represent thumbnails with no usable layout, not failed reads.
    payload = b""
    if visual is not None:
        payload = (_HEADER.pack(visual.phash, visual.dhash, visual.ratio, visual.focus,
                                visual.brightness, visual.exposure)
                   + visual.layout.astype("<f4", copy=False).tobytes()
                   + visual.color.tobytes())
    return payload + blake2s(key + payload, digest_size=_CHECKSUM).digest()


def _unpack(key, blob):
    if not isinstance(blob, bytes) or len(blob) not in (_CHECKSUM, _SIZE + _CHECKSUM):
        raise ValueError("invalid feature size")
    payload, checksum = blob[:-_CHECKSUM], blob[-_CHECKSUM:]
    if checksum != blake2s(key + payload, digest_size=_CHECKSUM).digest():
        raise ValueError("invalid feature checksum")
    if not payload:
        return None
    return Visual(*_HEADER.unpack_from(payload),
                  np.frombuffer(payload, "<f4", 144, _HEADER.size),
                  np.frombuffer(payload, "u1", 192, _HEADER.size + 144 * 4).reshape(64, 3))


class FeatureCache:
    """Only hold one lookup batch and one write batch in addition to the matcher."""
    def __init__(self, folder):
        self.db = None
        self.writable = False
        self.pending = []
        if folder is None:
            return
        try:
            path = Path(folder) / _FILENAME
            if path.is_symlink() or (path.exists() and (not path.is_file() or path.stat().st_nlink != 1)):
                return
            self.db = sqlite3.connect(path, timeout=.25)
            self.db.execute("PRAGMA trusted_schema=OFF")
            self.db.execute("PRAGMA temp_store=MEMORY")
            self.db.execute("PRAGMA synchronous=NORMAL")
            # Do not let a cache of removed sources grow indefinitely.
            pages = 128 * 1024**2 // self.db.execute("PRAGMA page_size").fetchone()[0]
            self.db.execute(f"PRAGMA max_page_count={pages}")
            self.db.execute("""CREATE TABLE IF NOT EXISTS features(
                digest BLOB PRIMARY KEY, version INTEGER NOT NULL, payload BLOB NOT NULL
            ) WITHOUT ROWID""")
            self.writable = True
        except (OSError, sqlite3.Error):
            self.close()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.flush()  # Also finish the partial batch on cancellation.
        self.close()

    def close(self):
        if self.db is not None:
            self.db.close()
            self.db = None
        self.writable = False

    def read(self, batch):
        hits = {}
        if self.db is None:
            return hits
        keys = [bytes.fromhex(digest) for copies in batch
                if isinstance(digest := copies[0].get("sha256"), str) and _DIGEST.fullmatch(digest)]
        if not keys:
            return hits
        try:
            columns = ",".join("?" for _ in keys)
            rows = self.db.execute(f"SELECT digest,payload FROM features WHERE version=? "
                                   f"AND digest IN ({columns})", [VERSION, *keys])
            for key, blob in rows:
                if not isinstance(key, bytes):
                    continue
                try:
                    hits[key.hex()] = _unpack(key, blob)
                except ValueError:
                    continue  # A damaged row is re-extracted and replaced.
        except sqlite3.Error:
            self.close()
        return hits

    def put(self, digest, visual):
        if self.writable and isinstance(digest, str) and _DIGEST.fullmatch(digest):
            key = bytes.fromhex(digest)
            self.pending.append((key, VERSION, _pack(key, visual)))
            if len(self.pending) >= BATCH:
                self.flush()

    def flush(self):
        if self.pending and self.writable:
            try:
                with self.db:
                    self.db.executemany("INSERT OR REPLACE INTO features VALUES(?,?,?)", self.pending)
            except sqlite3.Error:
                # Full disk or read-only cache: existing hits remain useful.
                self.writable = False
            self.pending.clear()
