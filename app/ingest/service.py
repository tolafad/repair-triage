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
    outcome: str        # queued | created | duplicate | replaced | unchanged | updated | archived | restored | deleted | failed
    doc_id: str | None
    version: int | None
    message: str
    stats: SyncStats | None = None
    calls: CallLog | None = None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _review_note(meta: DocumentMeta) -> str:
    """Said in the result message when a label the filters depend on is missing (docs/test-plan.md AB3)."""
    if not meta.missing_labels:
        return ""
    note = f" Labels need review: {', '.join(meta.missing_labels)} not set."
    if "awaab_phase" in meta.missing_labels:
        note += " Until awaab_phase is set, no answer will cite this document."
    return note


def _title(ex: Extracted, filename: str) -> str:
    # A DOCX title is its first top-level heading; PDF headings are section titles, so a
    # PDF is named after its file.
    if ex.file_type == "docx":
        for line in ex.markdown.splitlines():
            if line.startswith("# "):
                return line[2:].strip()
    return Path(filename).stem


def _never_worked(meta: DocumentMeta) -> bool:
    """A failed first upload: no version was ever indexed, so the same file may be retried.
    A failed replacement keeps the good version's chunk count, so it is not this."""
    return meta.state == "failed" and meta.chunk_count == 0


class DocumentService:
    def __init__(self, registry: Registry, files: FileStore, index: VectorIndex,
                 embedder: CachedEmbedder, bedrock: Bedrock):
        self.registry, self.files, self.index = registry, files, index
        self.embedder, self.bedrock = embedder, bedrock

    # ---------------------------------------------------------------- helpers

    def _chunks(self, meta: DocumentMeta) -> list[Chunk]:
        md = self.files.read(meta.doc_id, meta.version, "md")
        return chunk_markdown(md.decode("utf-8")) if md else []

    def _free_doc_id(self, base: str) -> str:
        if self.registry.get(base) is None:
            return base
        n = 2
        while self.registry.get(f"{base}-{n}") is not None:
            n += 1
        return f"{base}-{n}"

    def _busy(self, doc_id: str) -> Result | None:
        """Refuse metadata changes while a version is processing: finish() would write back
        the status and labels it was started with and undo them (docs/test-plan.md AA1)."""
        current = self.registry.get(doc_id)
        if current is not None and current.state == "processing":
            return Result("failed", doc_id, current.version, f"{doc_id} is still being processed: try again shortly.")
        return None

    def _missing(self, doc_id: str) -> Result:
        return Result("failed", doc_id, None, f"No document with ID '{doc_id}'.")

    def _resync(self, meta: DocumentMeta) -> SyncStats:
        """Rewrite a document's vectors after a metadata-only change (no new text)."""
        stats = sync_document(self.index, self.embedder, meta, self._chunks(meta))
        self.registry.put(meta)
        self.files.write(meta.doc_id, meta.version, "meta", meta.model_dump_json(indent=2).encode("utf-8"))
        return stats

    # ---------------------------------------------------------------- upload and replace
    #
    # Each runs in two halves so the web page can show progress (F10):
    #   start_upload / start_replace (in the request): duplicate checks, extraction, saving
    #     the file, and a "pending" metadata file; the document shows state "processing";
    #   finish(doc_id) (in the background worker): labels, chunks, embeddings, index sync.
    # upload() and replace() run both halves at once (command line and tests).

    def upload(self, data: bytes, filename: str, user: str) -> Result:
        started = self.start_upload(data, filename, user)
        if started.outcome != "queued":
            return started
        done = self.finish(started.doc_id)
        note = started.message.split("processing.", 1)[1].strip()  # e.g. the "use Replace" hint
        if note:
            done.message = f"{done.message} {note}"
        return done

    def replace(self, doc_id: str, data: bytes, filename: str, user: str) -> Result:
        started = self.start_replace(doc_id, data, filename, user)
        return self.finish(doc_id) if started.outcome == "queued" else started

    def _queue(self, pending: DocumentMeta, data: bytes, markdown: str) -> None:
        self.files.write(pending.doc_id, pending.version, "raw", data)
        self.files.write(pending.doc_id, pending.version, "md", markdown.encode("utf-8"))
        self.files.write_pending(pending.doc_id, pending.model_dump_json().encode("utf-8"))

    def start_upload(self, data: bytes, filename: str, user: str) -> Result:
        content_hash = hashlib.sha256(data).hexdigest()
        existing = self.registry.find_by_hash(content_hash)
        if existing and not _never_worked(existing):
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
        self._queue(meta, data, ex.markdown)
        self.registry.put(meta)  # a new document appears at once, state "processing"
        message = f"{doc_id} uploaded: processing."
        if doc_id != base:
            message += (f" A document called '{base}' already exists, so this was stored separately;"
                        " use Replace on that document if this is a new version of it.")
        return Result("queued", doc_id, 1, message)

    def start_replace(self, doc_id: str, data: bytes, filename: str, user: str) -> Result:
        current = self.registry.get(doc_id)
        if current is None:
            return self._missing(doc_id)
        if current.status == "archived":
            return Result("failed", doc_id, current.version, f"{doc_id} is archived: restore it before replacing it.")
        if current.state == "processing":
            return Result("failed", doc_id, current.version, f"{doc_id} is still being processed: try again shortly.")
        content_hash = hashlib.sha256(data).hexdigest()
        if content_hash == current.content_hash and not _never_worked(current):
            return Result("unchanged", doc_id, current.version, f"Same file as {doc_id} v{current.version}: no change.")
        other = self.registry.find_by_hash(content_hash)
        if other and other.doc_id != doc_id and not _never_worked(other):
            return Result("duplicate", other.doc_id, other.version,
                          f"This file is already {other.doc_id} v{other.version}: {doc_id} not changed.")
        try:
            ex = extract(data, filename)
        except ExtractionError as exc:
            return self._replacement_failed(current, str(exc))

        pending = current.model_copy(update={
            "version": current.version + 1, "title": _title(ex, filename), "source": filename,
            "file_type": ex.file_type, "content_hash": content_hash, "uploaded_by": user,
            "uploaded_at": _now(), "status": "active", "state": "processing", "error": None,
            "processing_log": [],
        })
        self._queue(pending, data, ex.markdown)
        # The current version stays in use (and in the index) until finish() succeeds.
        self.registry.put(current.model_copy(update={"state": "processing", "error": None}))
        return Result("queued", doc_id, current.version, f"{doc_id}: v{pending.version} uploaded, processing.")

    def _replacement_failed(self, current: DocumentMeta, reason: str) -> Result:
        message = f"Replacement failed: {reason}. v{current.version} is still in use."
        self.registry.put(current.model_copy(update={"state": "failed", "error": message}))
        return Result("failed", current.doc_id, current.version, message)

    def finish(self, doc_id: str) -> Result:
        """The slow half (background worker): label, chunk, embed and sync the pending version."""
        raw = self.files.read_pending(doc_id)
        if raw is None:
            return Result("failed", doc_id, None, f"Nothing pending for {doc_id}.")
        pending = DocumentMeta.model_validate_json(raw)
        current = self.registry.get(doc_id)
        is_new = pending.version == 1
        markdown = (self.files.read(doc_id, pending.version, "md") or b"").decode("utf-8")
        calls = CallLog()
        try:
            meta = label_document(self.bedrock, calls, pending, markdown)  # human fields are kept
            chunks = chunk_markdown(markdown)
            meta = meta.model_copy(update={"chunk_count": len(chunks)})
            stats = sync_document(self.index, self.embedder, meta, chunks)
        except Exception as exc:  # Titan or S3 Vectors: sync writes nothing on failure (K9)
            self.files.clear_pending(doc_id)
            if is_new or current is None:
                message = f"Indexing failed: {exc}"
                self.registry.put(pending.model_copy(update={"state": "failed", "error": message}))
                return Result("failed", doc_id, None, message, calls=calls)
            return self._replacement_failed(current, f"indexing error: {exc}")

        meta = meta.model_copy(update={"state": "ready", "error": None})
        self.files.write(doc_id, meta.version, "meta", meta.model_dump_json(indent=2).encode("utf-8"))
        if not is_new and current is not None:
            self.registry.supersede(doc_id, current.version)
        self.registry.put(meta)
        self.files.clear_pending(doc_id)
        if is_new:
            return Result("created", doc_id, 1, f"Created {doc_id} v1 ({len(chunks)} chunks)." + _review_note(meta), stats, calls)
        return Result("replaced", doc_id, meta.version,
                      f"{doc_id} is now v{meta.version}: {stats.embedded} chunks embedded, "
                      f"{stats.deleted} removed, {stats.unchanged} unchanged." + _review_note(meta), stats, calls)

    # ---------------------------------------------------------------- metadata-only changes

    def correct(self, doc_id: str, field: str, value, user: str) -> Result:
        current = self.registry.get(doc_id)
        if current is None:
            return self._missing(doc_id)
        if (busy := self._busy(doc_id)):
            return busy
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
        if (busy := self._busy(doc_id)):
            return busy
        md = self.files.read(doc_id, current.version, "md")
        calls = CallLog()
        meta = label_document(self.bedrock, calls, current, md.decode("utf-8") if md else "")
        meta = meta.model_copy(update={"processing_log": [*meta.processing_log, f"{_now()} {user} re-labelled"]})
        stats = self._resync(meta)
        return Result("updated", doc_id, meta.version, f"{doc_id} re-labelled.", stats, calls)

    def resync(self, doc_id: str, user: str) -> Result:
        """Rewrite the document's vectors from the registry's current record. No model call, and
        no change to version, status or labels: a repair after the vector metadata changed shape
        (test plan AG)."""
        current = self.registry.get(doc_id)
        if current is None:
            return self._missing(doc_id)
        if (busy := self._busy(doc_id)):
            return busy
        stats = self._resync(current)
        return Result("updated", doc_id, current.version, f"{doc_id} re-synced.", stats)

    def _set_status(self, doc_id: str, status: str, user: str, outcome: str) -> Result:
        current = self.registry.get(doc_id)
        if current is None:
            return self._missing(doc_id)
        if (busy := self._busy(doc_id)):
            return busy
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


def default_document_service(runs_dir: str | Path = "runs") -> DocumentService:
    """The real service: S3 Vectors index named in SSM, Titan with the local embedding cache,
    Haiku for labels, and the local registry and files under runs/ (DynamoDB and S3 with the
    deployment). Used by the web app and tools/docs.py."""
    import boto3

    from app import config
    from app.ingest.embed import EmbeddingCache, TitanEmbedder

    runs = Path(runs_dir)
    ssm = boto3.client("ssm", region_name=config.AWS_REGION)
    param = lambda name: ssm.get_parameter(Name=name)["Parameter"]["Value"]  # noqa: E731
    index = VectorIndex(boto3.client("s3vectors", region_name=config.AWS_REGION),
                        param("/gde-final/vector-bucket"), param("/gde-final/vector-index"))
    embedder = CachedEmbedder(TitanEmbedder(), EmbeddingCache(runs / "embeddings.sqlite"))
    return DocumentService(Registry(runs / "registry.sqlite"), FileStore(runs / "docs"), index, embedder, Bedrock())
