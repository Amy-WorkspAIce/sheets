"""SQLite storage: workbooks and their revisions.

A workbook's content is JSON (see ``app.book``). Every change is kept as a revision: Amy's
edits, imports and restores always add one; the grid's saves update the latest revision while
the same person keeps editing, and start a new one after a pause.
"""

import json
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS workbooks (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    data TEXT NOT NULL,
    text TEXT NOT NULL DEFAULT '',  -- the cells' text, for search
    version INTEGER NOT NULL DEFAULT 1,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    updated_by TEXT NOT NULL DEFAULT 'you',
    deleted_at REAL
);
CREATE INDEX IF NOT EXISTS workbooks_by_update ON workbooks(deleted_at, updated_at);
CREATE TABLE IF NOT EXISTS revisions (
    id TEXT PRIMARY KEY,
    workbook_id TEXT NOT NULL REFERENCES workbooks(id) ON DELETE CASCADE,
    version INTEGER NOT NULL,
    title TEXT NOT NULL,
    data TEXT NOT NULL,
    author TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS revisions_by_workbook ON revisions(workbook_id, created_at);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""

COALESCE_SECONDS = 10 * 60
MAX_REVISIONS = 200


def new_id() -> str:
    return uuid.uuid4().hex[:12]


def _row(row: sqlite3.Row | None) -> dict | None:
    if row is None:
        return None
    out = dict(row)
    if "data" in out:
        out["data"] = json.loads(out["data"])
    return out


class Database:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)

    @contextmanager
    def connect(self):
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def all_ids(self) -> list[str]:
        with self.connect() as db:
            return [r[0] for r in db.execute("SELECT id FROM workbooks").fetchall()]

    def list_workbooks(self, trash: bool = False, limit: int = 500) -> list[dict]:
        where = "deleted_at IS NOT NULL" if trash else "deleted_at IS NULL"
        with self.connect() as db:
            sql = (
                "SELECT id, title, substr(text, 1, 200) AS preview, version, created_at, "
                f"updated_at, updated_by, deleted_at FROM workbooks WHERE {where} "
                "ORDER BY updated_at DESC LIMIT ?"
            )
            return [dict(r) for r in db.execute(sql, (limit,)).fetchall()]

    def get(self, wb_id: str, deleted: bool = False) -> dict | None:
        with self.connect() as db:
            row = db.execute("SELECT * FROM workbooks WHERE id = ?", (wb_id,)).fetchone()
        if row is None or (row["deleted_at"] is not None and not deleted):
            return None
        return _row(row)

    def search(self, query: str, limit: int = 20) -> list[dict]:
        words = [w for w in query.lower().split() if w][:8]
        if not words:
            return self.list_workbooks(limit=limit)
        clauses = " AND ".join(["(lower(title) LIKE ? OR lower(text) LIKE ?)"] * len(words))
        params: list = []
        for w in words:
            params += [f"%{w}%", f"%{w}%"]
        with self.connect() as db:
            sql = (
                "SELECT id, title, substr(text, 1, 200) AS preview, version, created_at, "
                f"updated_at, updated_by FROM workbooks WHERE deleted_at IS NULL AND {clauses} "
                "ORDER BY (lower(title) LIKE ?) DESC, updated_at DESC LIMIT ?"
            )
            rows = db.execute(sql, (*params, f"%{words[0]}%", limit)).fetchall()
        return [dict(r) for r in rows]

    def create(self, title: str, data: dict, text: str, author: str, note: str) -> dict:
        now = time.time()
        wb = {"id": new_id(), "title": title, "data": data, "text": text, "version": 1,
              "created_at": now, "updated_at": now, "updated_by": author, "deleted_at": None}  # fmt: skip
        with self.connect() as db:
            db.execute(
                "INSERT INTO workbooks VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (wb["id"], title, json.dumps(data), text, 1, now, now, author, None),
            )
            self._add_revision(db, wb, author, note, now)
        return wb

    def update(self, wb_id: str, change, author: str, note: str, new_revision: bool) -> dict:
        """Apply ``change(workbook) -> (title, data, text)`` to the latest version, in one
        transaction (so concurrent edits never overwrite each other). KeyError if missing."""
        now = time.time()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT * FROM workbooks WHERE id = ? AND deleted_at IS NULL", (wb_id,)
            ).fetchone()
            if row is None:
                raise KeyError(wb_id)
            wb = _row(row)
            title, data, text = change(wb)
            wb |= {"title": title, "data": data, "text": text, "version": wb["version"] + 1,
                   "updated_at": now, "updated_by": author}  # fmt: skip
            db.execute(
                "UPDATE workbooks SET title = ?, data = ?, text = ?, version = ?, updated_at = ?, "
                "updated_by = ? WHERE id = ?",
                (title, json.dumps(data), text, wb["version"], now, author, wb_id),
            )
            last = db.execute(
                "SELECT * FROM revisions WHERE workbook_id = ? ORDER BY created_at DESC LIMIT 1",
                (wb_id,),
            ).fetchone()
            if (
                not new_revision
                and last is not None
                and last["author"] == author == "you"
                and now - last["created_at"] < COALESCE_SECONDS
            ):
                db.execute(
                    "UPDATE revisions SET version = ?, title = ?, data = ?, updated_at = ? "
                    "WHERE id = ?",
                    (wb["version"], title, json.dumps(data), now, last["id"]),
                )
            else:
                self._add_revision(db, wb, author, note, now)
        return wb

    def _add_revision(self, db, wb: dict, author: str, note: str, now: float) -> None:
        db.execute(
            "INSERT INTO revisions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (new_id(), wb["id"], wb["version"], wb["title"], json.dumps(wb["data"]), author,
             note[:300], now, now),
        )  # fmt: skip
        db.execute(
            "DELETE FROM revisions WHERE workbook_id = ? AND id NOT IN (SELECT id FROM revisions "
            "WHERE workbook_id = ? ORDER BY created_at DESC LIMIT ?)",
            (wb["id"], wb["id"], MAX_REVISIONS),
        )

    def trash(self, wb_id: str) -> bool:
        with self.connect() as db:
            cur = db.execute(
                "UPDATE workbooks SET deleted_at = ? WHERE id = ? AND deleted_at IS NULL",
                (time.time(), wb_id),
            )
        return cur.rowcount > 0

    def untrash(self, wb_id: str) -> bool:
        with self.connect() as db:
            cur = db.execute(
                "UPDATE workbooks SET deleted_at = NULL WHERE id = ? AND deleted_at IS NOT NULL",
                (wb_id,),
            )
        return cur.rowcount > 0

    def purge(self, wb_id: str) -> bool:
        with self.connect() as db:
            cur = db.execute(
                "DELETE FROM workbooks WHERE id = ? AND deleted_at IS NOT NULL", (wb_id,)
            )
        return cur.rowcount > 0

    def purge_older_than(self, seconds: float) -> int:
        with self.connect() as db:
            cur = db.execute(
                "DELETE FROM workbooks WHERE deleted_at IS NOT NULL AND deleted_at < ?",
                (time.time() - seconds,),
            )
        return cur.rowcount

    def revisions(self, wb_id: str) -> list[dict]:
        with self.connect() as db:
            rows = db.execute(
                "SELECT id, version, title, author, note, created_at, updated_at FROM revisions "
                "WHERE workbook_id = ? ORDER BY created_at DESC",
                (wb_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    def revision(self, wb_id: str, rev_id: str) -> dict | None:
        with self.connect() as db:
            row = db.execute(
                "SELECT * FROM revisions WHERE workbook_id = ? AND id = ?", (wb_id, rev_id)
            ).fetchone()
        return _row(row)

    # ---- settings ----

    def setting(self, key: str, default: str | None = None) -> str | None:
        with self.connect() as db:
            row = db.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return row[0] if row else default

    def set_setting(self, key: str, value: str | None) -> None:
        with self.connect() as db:
            if value is None:
                db.execute("DELETE FROM settings WHERE key = ?", (key,))
            else:
                db.execute("INSERT INTO settings VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                           (key, value))  # fmt: skip
