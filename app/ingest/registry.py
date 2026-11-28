"""The document registry (R2, R6): the current metadata of each document, every version's
metadata, and tombstones for deleted documents. SQLite for local runs; the DynamoDB
version comes with the deployment.

FileStore keeps each version's raw file, Markdown and metadata JSON (raw/, md/, meta/
in the plan): a local folder now, the S3 docs bucket with the deployment.
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from app.ingest.metadata import DocumentMeta


class Registry:
    def __init__(self, path: Path | str):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        # Shared by web request threads and the background worker thread.
        self.conn = sqlite3.connect(str(path), check_same_thread=False)
        self.conn.executescript("""
            CREATE TABLE IF NOT EXISTS documents (doc_id TEXT PRIMARY KEY, meta TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS versions (doc_id TEXT NOT NULL, version INTEGER NOT NULL,
                meta TEXT NOT NULL, PRIMARY KEY (doc_id, version));
            CREATE TABLE IF NOT EXISTS tombstones (doc_id TEXT NOT NULL, version INTEGER NOT NULL,
                content_hash TEXT NOT NULL, deleted_by TEXT NOT NULL, deleted_at TEXT NOT NULL);
        """)

    def get(self, doc_id: str) -> DocumentMeta | None:
        row = self.conn.execute("SELECT meta FROM documents WHERE doc_id = ?", (doc_id,)).fetchone()
        return DocumentMeta.model_validate_json(row[0]) if row else None

    def all(self) -> list[DocumentMeta]:
        rows = self.conn.execute("SELECT meta FROM documents ORDER BY doc_id").fetchall()
        return [DocumentMeta.model_validate_json(r[0]) for r in rows]

    def find_by_hash(self, content_hash: str) -> DocumentMeta | None:
        """The current version of any document with this file hash (failed uploads included)."""
        return next((m for m in self.all() if m.content_hash == content_hash), None)

    def put(self, meta: DocumentMeta) -> None:
        """Store meta as the document's current version (and in its history)."""
        data = meta.model_dump_json()
        with self.conn:
            self.conn.execute("INSERT OR REPLACE INTO documents VALUES (?, ?)", (meta.doc_id, data))
            self.conn.execute("INSERT OR REPLACE INTO versions VALUES (?, ?, ?)", (meta.doc_id, meta.version, data))

    def supersede(self, doc_id: str, version: int) -> None:
        row = self.conn.execute("SELECT meta FROM versions WHERE doc_id = ? AND version = ?",
                                (doc_id, version)).fetchone()
        if row:
            old = DocumentMeta.model_validate_json(row[0]).model_copy(update={"status": "superseded"})
            with self.conn:
                self.conn.execute("UPDATE versions SET meta = ? WHERE doc_id = ? AND version = ?",
                                  (old.model_dump_json(), doc_id, version))

    def history(self, doc_id: str) -> list[DocumentMeta]:
        rows = self.conn.execute("SELECT meta FROM versions WHERE doc_id = ? ORDER BY version",
                                 (doc_id,)).fetchall()
        return [DocumentMeta.model_validate_json(r[0]) for r in rows]

    def delete(self, doc_id: str, deleted_by: str) -> None:
        meta = self.get(doc_id)
        if meta is None:
            return
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with self.conn:
            self.conn.execute("INSERT INTO tombstones VALUES (?, ?, ?, ?, ?)",
                              (doc_id, meta.version, meta.content_hash, deleted_by, now))
            self.conn.execute("DELETE FROM documents WHERE doc_id = ?", (doc_id,))
            self.conn.execute("DELETE FROM versions WHERE doc_id = ?", (doc_id,))

    def tombstones(self) -> list[dict]:
        cur = self.conn.execute("SELECT doc_id, version, content_hash, deleted_by, deleted_at FROM tombstones")
        cols = [c[0] for c in cur.description]
        return [dict(zip(cols, row)) for row in cur.fetchall()]


class FileStore:
    """<root>/<doc_id>/v<N>/{raw, document.md, meta.json}."""
    NAMES = {"raw": "raw", "md": "document.md", "meta": "meta.json"}

    def __init__(self, root: Path | str):
        self.root = Path(root)

    def _path(self, doc_id: str, version: int, kind: str) -> Path:
        return self.root / doc_id / f"v{version}" / self.NAMES[kind]

    def write(self, doc_id: str, version: int, kind: str, data: bytes) -> None:
        path = self._path(doc_id, version, kind)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    def read(self, doc_id: str, version: int, kind: str) -> bytes | None:
        path = self._path(doc_id, version, kind)
        return path.read_bytes() if path.exists() else None

    def write_pending(self, doc_id: str, data: bytes) -> None:
        """Metadata of a version waiting for the background worker (one at a time per document)."""
        path = self.root / doc_id / "pending.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    def read_pending(self, doc_id: str) -> bytes | None:
        path = self.root / doc_id / "pending.json"
        return path.read_bytes() if path.exists() else None

    def clear_pending(self, doc_id: str) -> None:
        path = self.root / doc_id / "pending.json"
        if path.exists():
            path.unlink()

    def delete_document(self, doc_id: str) -> None:
        # Files only: OneDrive can refuse to delete folders mid-sync (CLAUDE.md).
        folder = self.root / doc_id
        if folder.exists():
            for f in folder.rglob("*"):
                if f.is_file():
                    f.unlink()
