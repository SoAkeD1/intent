"""Team prompt library in SQLite with full-text search and versioning."""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone

from .config import path, section

_SCHEMA = """
CREATE TABLE IF NOT EXISTS prompts (
    id INTEGER PRIMARY KEY,
    title TEXT NOT NULL,
    body TEXT NOT NULL,
    target TEXT,
    department TEXT,
    tags TEXT,
    score INTEGER,
    version INTEGER NOT NULL DEFAULT 1,
    parent_id INTEGER REFERENCES prompts(id),
    created_at TEXT NOT NULL
);
CREATE VIRTUAL TABLE IF NOT EXISTS prompts_fts USING fts5(title, body, tags, department, content='prompts', content_rowid='id');
CREATE TRIGGER IF NOT EXISTS prompts_ai AFTER INSERT ON prompts BEGIN
  INSERT INTO prompts_fts(rowid, title, body, tags, department) VALUES (new.id, new.title, new.body, new.tags, new.department);
END;
"""


def _conn() -> sqlite3.Connection:
    c = sqlite3.connect(path(section("library")["db"]))
    c.row_factory = sqlite3.Row
    c.executescript(_SCHEMA)
    return c


def save(title: str, body: str, target: str = "", department: str = "", tags: str = "",
         score: int | None = None, parent_id: int | None = None) -> int:
    """Save a prompt. Passing parent_id stores it as the next version of that prompt."""
    with _conn() as c:
        version = 1
        if parent_id:
            row = c.execute("SELECT MAX(version) v FROM prompts WHERE id=? OR parent_id=?",
                            (parent_id, parent_id)).fetchone()
            version = (row["v"] or 0) + 1
        cur = c.execute(
            "INSERT INTO prompts(title, body, target, department, tags, score, version, parent_id, created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (title, body, target, department, tags, score, version, parent_id,
             datetime.now(timezone.utc).isoformat(timespec="seconds")))
        return cur.lastrowid


def search(query: str = "", department: str = "", limit: int = 20) -> list[dict]:
    with _conn() as c:
        if query.strip():
            terms = " ".join(f'"{w}"' for w in query.replace('"', " ").split())
            sql = ("SELECT p.* FROM prompts_fts f JOIN prompts p ON p.id=f.rowid "
                   "WHERE prompts_fts MATCH ? " + ("AND p.department=? " if department else "") +
                   "ORDER BY rank LIMIT ?")
            args = [terms] + ([department] if department else []) + [limit]
        else:
            sql = "SELECT * FROM prompts " + ("WHERE department=? " if department else "") + \
                  "ORDER BY created_at DESC LIMIT ?"
            args = ([department] if department else []) + [limit]
        return [dict(r) for r in c.execute(sql, args)]


def get(prompt_id: int) -> dict | None:
    with _conn() as c:
        r = c.execute("SELECT * FROM prompts WHERE id=?", (prompt_id,)).fetchone()
        return dict(r) if r else None
