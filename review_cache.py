"""Local comparison snapshot, separate from source photos and quarantine records."""
from contextlib import closing
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from uuid import uuid4

import similar


VERSION = 1   # Bump when grouping criteria change.


def _keys(photos):
    return {p["id"]: p["sha256"] for p in photos if p.get("kind") == "photo"}


def _fingerprint(keys):
    digest = sha256()
    for pk in sorted(keys):
        digest.update(f"{pk}/{keys[pk]}\n".encode("ascii"))
    return digest.hexdigest()


class ReviewCache:
    def __init__(self, data_dir):
        self.path = Path(data_dir) / "similar-review.sqlite3"
        self.generation = self.stamp = self.fingerprint = ""
        self.focus = 0
        self.records = []
        self.drafts = {}
        self.reused = False
        self.changed = False
        self.warning = ""

    def _open(self):
        db = sqlite3.connect(self.path, timeout=2)
        db.execute("PRAGMA trusted_schema=OFF")
        return db

    def read(self):
        if not self.path.exists():
            return False
        with closing(self._open()) as db:
            db.execute("BEGIN")
            if db.execute("PRAGMA user_version").fetchone()[0] != VERSION:
                return False
            row = db.execute("SELECT generation,stamp,fingerprint,focus,groups_json FROM snapshot WHERE id=1").fetchone()
            if not row:
                return False
            generation, stamp, fingerprint, focus, encoded = row
            records = json.loads(encoded)
            if not isinstance(records, list):
                raise ValueError("缓存内容无效")
            drafts = {key: (keeper, json.loads(selected)) for key,keeper,selected in
                      db.execute("SELECT group_key,keeper,selected FROM draft")}
        self.generation, self.stamp, self.fingerprint, self.focus = generation, stamp, fingerprint, focus
        self.records, self.drafts = records, drafts
        self.reused = True
        return True

    def _publish(self, records, fingerprint, cancelled):
        # A cancelled job or a failed commit must leave the preceding review usable.
        generation = uuid4().hex
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
        encoded = json.dumps(records, ensure_ascii=False, separators=(",",":"), allow_nan=False)
        valid = {_fingerprint({pk: digest for pk,digest,_ in rows}) for _,rows in records}
        with closing(self._open()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("""CREATE TABLE IF NOT EXISTS snapshot(
                id INTEGER PRIMARY KEY, generation TEXT, stamp TEXT, fingerprint TEXT,
                focus INTEGER, groups_json TEXT)""")
            db.execute("""CREATE TABLE IF NOT EXISTS draft(
                group_key TEXT PRIMARY KEY, keeper INTEGER, selected TEXT)""")
            db.execute(f"PRAGMA user_version={VERSION}")
            db.execute("INSERT OR REPLACE INTO snapshot VALUES(1,?,?,?,?,?)",
                       (generation, stamp, fingerprint, self.focus, encoded))
            db.executemany("DELETE FROM draft WHERE group_key=?",
                           ((k,) for k in self.drafts if k not in valid))
            if cancelled():
                db.rollback()
                return False
        self.generation, self.stamp = generation, stamp
        return True

    def compare(self, photos, progress, cancelled, force=False):
        try:
            hit = self.read()
        except (ValueError, sqlite3.DatabaseError, TypeError):
            hit = False
        if cancelled():
            return
        if hit and not force:
            return
        groups = similar.find_groups(photos, progress, cancelled,cache_dir=self.path.parent)
        if cancelled():
            return
        records = [(float(g["confidence"]), [
            (p["id"], p["sha256"], g["reasons"][p["id"]]) for p in g["items"]
        ]) for g in groups]
        fingerprint = _fingerprint(_keys(photos))
        try:
            if not self._publish(records, fingerprint, cancelled):
                return
        except (OSError, sqlite3.DatabaseError):
            self.warning = "无法保存比较结果，请检查 数据盘空间和权限。"
            self.generation = ""
        self.records, self.fingerprint = records, fingerprint
        self.reused = False

    def resolve(self, photos):
        # Bind to current visible catalog rows only. Never trust a cached file path.
        current = {row["id"]:row for row in photos if row.get("kind")=="photo"}
        self.changed = _fingerprint(_keys(photos)) != self.fingerprint
        groups = []
        for confidence, records in self.records:
            rows, reasons = [], {}
            for pk, digest, reason in records:
                row = current.get(pk)
                if row and row["sha256"] == digest:
                    rows.append(row)
                    reasons[pk] = reason
            if len(rows)<2:
                continue
            # Near matches are only proven relative to the original group leader.
            if confidence<1 and rows[0]["id"] != records[0][0]:
                continue
            key = _fingerprint(_keys(rows))
            ids = set(reasons)
            keeper, selected = self.drafts.get(key, (rows[0]["id"], []))
            if keeper not in ids or not isinstance(selected,list) or not set(selected) <= ids or keeper in selected:
                keeper, selected = rows[0]["id"], []
            groups.append(dict(items=rows,reasons=reasons,confidence=confidence,
                               key=key,keeper=keeper,selected=selected))
        return groups

    def save(self, group, *, focus_only=False):
        self.focus = group["items"][0]["id"]
        if not focus_only:
            self.drafts[group["key"]] = (group["keeper"], list(group["selected"]))
        if not self.generation:
            return
        try:
            with closing(self._open()) as db, db:
                updated = db.execute("UPDATE snapshot SET focus=? WHERE id=1 AND generation=?",
                                     (self.focus, self.generation))
                if not updated.rowcount:
                    self.warning = "比较结果已更新，请重新打开相似清理。"
                    return
                if not focus_only:
                    db.execute("INSERT OR REPLACE INTO draft VALUES(?,?,?)",
                               (group["key"],group["keeper"],json.dumps(group["selected"])))
            self.warning = ""
        except (OSError, sqlite3.DatabaseError):
            self.warning = "本次选择未写入缓存，请检查 数据盘空间和权限。"
