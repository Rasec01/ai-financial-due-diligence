"""
Human review queue (SQLite). Anything the system cannot verify lands here: answers with
unsupported claims, extracted values on statements whose identity checks fail, covenant
extractions with low confidence, and analysis findings. A reviewer approves, corrects or
rejects each item; corrections are exported as gold annotations, so review feeds the
evaluation set.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from ..models import ReviewItem

SCHEMA = """
CREATE TABLE IF NOT EXISTS review_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    reason TEXT NOT NULL,
    payload TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    reviewer TEXT,
    correction TEXT,
    notes TEXT,
    created_at TEXT NOT NULL,
    decided_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_review_status ON review_items(status, doc_id);
"""


class ReviewQueue:
    def __init__(self, path: str | Path = "review.db"):
        self.path = str(path)
        self.db = sqlite3.connect(self.path, check_same_thread=False)
        self.db.executescript(SCHEMA)

    def add(self, doc_id: str, kind: str, reason: str, payload: dict) -> int:
        cur = self.db.execute(
            "INSERT INTO review_items (doc_id, kind, reason, payload, created_at) VALUES (?, ?, ?, ?, ?)",
            (doc_id, kind, reason, json.dumps(payload, default=str), datetime.now(timezone.utc).isoformat()))
        self.db.commit()
        return int(cur.lastrowid)

    def _row(self, r) -> ReviewItem:
        return ReviewItem(id=r[0], doc_id=r[1], kind=r[2], reason=r[3], payload=json.loads(r[4]), status=r[5],
                          reviewer=r[6], correction=json.loads(r[7]) if r[7] else None, notes=r[8],
                          created_at=r[9], decided_at=r[10])

    def list(self, status: str | None = "pending", doc_id: str | None = None, kind: str | None = None) -> list[ReviewItem]:
        q, args = "SELECT * FROM review_items WHERE 1=1", []
        for col, val in (("status", status), ("doc_id", doc_id), ("kind", kind)):
            if val:
                q += f" AND {col} = ?"
                args.append(val)
        return [self._row(r) for r in self.db.execute(q + " ORDER BY id", args)]

    def get(self, item_id: int) -> ReviewItem:
        r = self.db.execute("SELECT * FROM review_items WHERE id = ?", (item_id,)).fetchone()
        if not r:
            raise KeyError(item_id)
        return self._row(r)

    def decide(self, item_id: int, status: str, reviewer: str, correction: dict | None = None,
               notes: str | None = None) -> ReviewItem:
        if status not in ("approved", "corrected", "rejected"):
            raise ValueError("status must be approved, corrected or rejected")
        if status == "corrected" and not correction:
            raise ValueError("a correction is required when status is 'corrected'")
        self.get(item_id)
        self.db.execute("UPDATE review_items SET status=?, reviewer=?, correction=?, notes=?, decided_at=? WHERE id=?",
                        (status, reviewer, json.dumps(correction) if correction else None, notes,
                         datetime.now(timezone.utc).isoformat(), item_id))
        self.db.commit()
        return self.get(item_id)

    def stats(self) -> dict:
        return {f"{k}:{s}": n for k, s, n in self.db.execute(
            "SELECT kind, status, COUNT(*) FROM review_items GROUP BY kind, status")}

    def export_corrections(self) -> list[dict]:
        """Corrected values, in the gold-annotation format, for merging into data/annotations."""
        out = []
        for it in self.list(status="corrected", kind="value"):
            out.append({"doc_id": it.doc_id, **it.correction, "status": "verified", "reviewed_by": it.reviewer})
        return out
