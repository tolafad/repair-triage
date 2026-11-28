"""Document flows (R2, R6): upload, replace, correct labels, archive, restore, delete.

Rules (docs/test-plan.md section L):
- the index only holds each document's current version: a replacement keeps the
  doc_id, so unchanged chunks keep their vectors, changed ones are re-embedded and
  removed ones deleted;
- an upload whose file hash matches a current document is a duplicate: no work done;
- a replacement keeps human labels and re-labels the rest (F7);
- archive/restore only rewrite vector metadata (status), so they cost no embedding;
- delete removes vectors and files and leaves a tombstone;
- a failure is recorded on the document and never removes the version in use: the
  version number only moves on after the index sync has succeeded.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from app.bedrock import Bedrock, CallLog
from app.ingest.chunk import Chunk, chunk_markdown
from app.ingest.embed import CachedEmbedder
from app.ingest.extract import Extracted, ExtractionError, extract
from app.ingest.index import SyncStats, VectorIndex, delete_document, sync_document
from app.ingest.labels import correct_label, label_document
from app.ingest.metadata import DocumentMeta, make_doc_id
from app.ingest.registry import FileStore, Registry


@dataclass
class Result:
    outcome: str        # created | duplicate | replaced | unchanged | updated | archived | restored | deleted | failed
    doc_id: str | None
    version: int | None
    message: str
    stats: SyncStats | None = None
    calls: CallLog | None = None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _title(ex: Extracted, filename: str) -> str:
    # A DOCX title is its first top-level heading; PDF headings are section titles, so a
    # PDF is named after its file.
    if ex.file_type == "docx":
        for line in ex.markdown.splitlines():
            if line.startswith("# "):
                return line[2:].strip()
    return Path(filename).stem


class DocumentService:
    def __init__(self, registry: Registry, files: FileStore, index: VectorIndex,
                 embedder: CachedEmbedder, bedrock: Bedrock):
        self.registry, self.files, self.index = registry, files, index
        self.embedder, self.bedrock = embedder, bedrock

    # ---------------------------------------------------------------- helpers

    def _chunks(self, meta: DocumentMeta) -> list[Chunk]:
        md = self.files.read(meta.doc_id, meta.version, "md")
        return chunk_markdown(md.decode("utf-8")) if md else []

    def _store_files(self, meta: DocumentMeta, data: bytes, markdown: str) -> None:
        self.files.write(meta.doc_id, meta.version, "raw", data)
        self.files.write(meta.doc_id, meta.version, "md", markdown.encode("utf-8"))
        self.files.write(meta.doc_id, meta.version, "meta", meta.model_dump_json(indent=2).encode("utf-8"))

    def _free_doc_id(self, base: str) -> str:
        if self.registry.get(base) is None:
            return base
        n = 2
        while self.registry.get(f"{base}-{n}") is not None:
            n += 1
        return f"{base}-{n}"

    def _missing(self, doc_id: str) -> Result:
        return Result("failed", doc_id, None, f"No document with ID '{doc_id}'.")

    def _resync(self, meta: DocumentMeta) -> SyncStats:
        """Rewrite a document's vectors after a metadata-only change (no new text)."""
        stats = sync_document(self.index, self.embedder, meta, self._chunks(meta))
        self.registry.put(meta)
        self.files.write(meta.doc_id, meta.version, "meta", meta.model_dump_json(indent=2).encode("utf-8"))
        return stats

    # ---------------------------------------------------------------- upload

    def upload(self, data: bytes, filename: str, user: str) -> Result:
        content_hash = hashlib.sha256(data).hexdigest()
        existing = self.registry.find_by_hash(content_hash)
        if existing and existing.state != "failed":
            return Result("duplicate", existing.doc_id, existing.version,
                          f"Duplicate of {existing.doc_id} v{existing.version} ('{existing.title}'): nothing changed.")

        try:
            ex = extract(data, filename)
        except ExtractionError as exc:
            doc_id = existing.doc_id if existing else self._free_doc_id(make_doc_id(Path(filename).stem))
            failed = DocumentMeta(doc_id=doc_id, title=Path(filename).stem or doc_id, source=filename,
                                  file_type="pdf" if data.startswith(b"%PDF-") else "docx",
                                  content_hash=content_hash, uploaded_by=user, state="failed", error=str(exc))
            self.registry.put(failed)
            return Result("failed", doc_id, None, str(exc))

        title = _title(ex, filename)
        base = make_doc_id(title)
        doc_id = existing.doc_id if existing else self._free_doc_id(base)
        meta = DocumentMeta(doc_id=doc_id, title=title, source=filename, file_type=ex.file_type,
                            content_hash=content_hash, uploaded_by=user, state="processing")
        calls = CallLog()
        meta = label_document(self.bedrock, calls, meta, ex.markdown)
        chunks = chunk_markdown(ex.markdown)
        meta = meta.model_copy(update={"chunk_count": len(chunks)})
        try:
            stats = sync_document(self.index, self.embedder, meta, chunks)
        except Exception as exc:  # Titan or S3 Vectors: nothing was written (K9)
            self.registry.put(meta.model_copy(update={"state": "failed", "error": f"Indexing failed: {exc}"}))
            return Result("failed", doc_id, None, f"Indexing failed: {exc}", calls=calls)

        meta = meta.model_copy(update={"state": "ready", "error": None})
        self._store_files(meta, data, ex.markdown)
        self.registry.put(meta)
        message = f"Created {doc_id} v1 ({len(chunks)} chunks)."
        if doc_id != base:
            message += (f" A document called '{base}' already exists, so this was stored separately;"
                        " use Replace on that document if this is a new version of it.")
        return Result("created", doc_id, 1, message, stats, calls)

    # ---------------------------------------------------------------- replace

    def replace(self, doc_id: str, data: bytes, filename: str, user: str) -> Result:
        current = self.registry.get(doc_id)
        if current is None:
            return self._missing(doc_id)
        if current.status == "archived":
            return Result("failed", doc_id, current.version, f"{doc_id} is archived: restore it before replacing it.")
        content_hash = hashlib.sha256(data).hexdigest()
        if content_hash == current.content_hash and current.state != "failed":
            return Result("unchanged", doc_id, current.version, f"Same file as {doc_id} v{current.version}: no change.")
        other = self.registry.find_by_hash(content_hash)
        if other and other.doc_id != doc_id and other.state != "failed":
            return Result("duplicate", other.doc_id, other.version,
                          f"This file is already {other.doc_id} v{other.version}: {doc_id} not changed.")

        def fail(reason: str) -> Result:
            message = f"Replacement failed: {reason}. v{current.version} is still in use."
            self.registry.put(current.model_copy(update={"state": "failed", "error": message}))
            return Result("failed", doc_id, current.version, message)

        try:
            ex = extract(data, filename)
        except ExtractionError as exc:
            return fail(str(exc))

        new = current.model_copy(update={
            "version": current.version + 1, "title": _title(ex, filename), "source": filename,
            "file_type": ex.file_type, "content_hash": content_hash, "uploaded_by": user,
            "uploaded_at": _now(), "status": "active", "state": "processing", "error": None,
            "processing_log": [],
        })
        calls = CallLog()
        new = label_document(self.bedrock, calls, new, ex.markdown)  # human fields are kept
        chunks = chunk_markdown(ex.markdown)
        new = new.model_copy(update={"chunk_count": len(chunks)})
        try:
            stats = sync_document(self.index, self.embedder, new, chunks)
        except Exception as exc:
            return fail(f"indexing error: {exc}")

        new = new.model_copy(update={"state": "ready"})
        self._store_files(new, data, ex.markdown)
        self.registry.supersede(doc_id, current.version)
        self.registry.put(new)
        return Result("replaced", doc_id, new.version,
                      f"{doc_id} is now v{new.version}: {stats.embedded} chunks embedded, "
                      f"{stats.deleted} removed, {stats.unchanged} unchanged.", stats, calls)

    # ---------------------------------------------------------------- metadata-only changes

    def correct(self, doc_id: str, field: str, value, user: str) -> Result:
        current = self.registry.get(doc_id)
        if current is None:
            return self._missing(doc_id)
        meta = correct_label(current, field, value)  # raises ValueError outside the vocabulary
        meta = meta.model_copy(update={"processing_log": [
            *meta.processing_log, f"{_now()} {user} set {field} = {value!r}"]})
        stats = self._resync(meta)
        return Result("updated", doc_id, meta.version, f"{field} corrected on {doc_id}.", stats)

    def relabel(self, doc_id: str, user: str) -> Result:
        """Ask the model again for the current version's labels; human fields are kept (F7)."""
        current = self.registry.get(doc_id)
        if current is None:
            return self._missing(doc_id)
        md = self.files.read(doc_id, current.version, "md")
        calls = CallLog()
        meta = label_document(self.bedrock, calls, current, md.decode("utf-8") if md else "")
        meta = meta.model_copy(update={"processing_log": [*meta.processing_log, f"{_now()} {user} re-labelled"]})
        stats = self._resync(meta)
        return Result("updated", doc_id, meta.version, f"{doc_id} re-labelled.", stats, calls)

    def _set_status(self, doc_id: str, status: str, user: str, outcome: str) -> Result:
        current = self.registry.get(doc_id)
        if current is None:
            return self._missing(doc_id)
        meta = current.model_copy(update={"status": status, "processing_log": [
            *current.processing_log, f"{_now()} {user} set status = {status}"]})
        stats = self._resync(meta)
        return Result(outcome, doc_id, meta.version, f"{doc_id} is now {status}.", stats)

    def archive(self, doc_id: str, user: str) -> Result:
        return self._set_status(doc_id, "archived", user, "archived")

    def restore(self, doc_id: str, user: str) -> Result:
        return self._set_status(doc_id, "active", user, "restored")

    # ---------------------------------------------------------------- delete

    def delete(self, doc_id: str, user: str) -> Result:
        current = self.registry.get(doc_id)
        if current is None:
            return self._missing(doc_id)
        removed = delete_document(self.index, doc_id)
        self.files.delete_document(doc_id)
        self.registry.delete(doc_id, user)
        return Result("deleted", doc_id, current.version, f"{doc_id} deleted ({removed} vectors removed).")
