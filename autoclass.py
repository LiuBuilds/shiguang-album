"""Bounded second-pass inference on the local preview. No manual review queue."""
from threading import Event
from PIL import Image
from PySide6.QtCore import QThread, Signal
from vision import UNCERTAIN


class SecondLook(QThread):
    changed = Signal(int,str)
    def __init__(self,catalog,model):
        super().__init__()
        self.catalog=catalog
        self.model=model
        self.stop=Event()
        self.failed=set()

    def run(self):
        self.setPriority(QThread.LowPriority)
        with self.catalog._connect() as db:
            rows=db.execute("""
                SELECT id,sha256,vector FROM photos p
                WHERE kind='photo' AND score<? AND correction IS NULL
                  AND NOT EXISTS (SELECT 1 FROM ai_decisions a WHERE a.photo_id=p.id)
                  AND NOT EXISTS (SELECT 1 FROM quarantine q WHERE q.photo_id=p.id)
                  AND NOT EXISTS (SELECT 1 FROM hidden_photos h WHERE h.photo_id=p.id)
                ORDER BY id LIMIT 128
              """,(UNCERTAIN,)).fetchall()
            if not rows:
                return
            engine=self.model()
            for row in rows:
                if self.stop.is_set():
                    break
                try:
                    with Image.open(self.catalog._preview(row["sha256"])) as image:
                        answer,gap=engine.review(image.convert("RGB"),row["vector"])
                    if self.stop.is_set():
                        return
                    with db:
                        changed=db.execute("""
                            INSERT OR IGNORE INTO ai_decisions(photo_id,predicted,margin)
                            SELECT id,?,? FROM photos WHERE id=? AND sha256=? AND correction IS NULL
                            AND id NOT IN (SELECT photo_id FROM quarantine)
                            AND id NOT IN (SELECT photo_id FROM hidden_photos)
                        """,(answer,float(gap),row["id"],row["sha256"])).rowcount
                    if changed:
                        self.changed.emit(row["id"],answer)
                except Exception:
                    self.failed.add(row["id"])
