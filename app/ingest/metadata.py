"""The metadata sidecar for an ingested document (R2): meta/<doc_id>.json, validated.

Code sets identity, version, status and hash; labels come from app/ingest/labels.py.
Field list and meanings: docs/labels.md.
"""
from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, Field

from app.ingest.labels import SINGLE, Labels

DOC_ID_MAX = 60


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def make_doc_id(title: str) -> str:
    """'Riverside Homes — Repairs & Hazards' -> 'riverside-homes-repairs-hazards'."""
    folded = "".join(c for c in unicodedata.normalize("NFKD", title) if not unicodedata.combining(c))
    slug = re.sub(r"[^a-z0-9]+", "-", folded.lower()).strip("-")
    slug = slug[:DOC_ID_MAX].rstrip("-")
    return slug or "document"


class DocumentMeta(BaseModel):
    doc_id: str = Field(pattern=r"^[a-z0-9]+(-[a-z0-9]+)*$", max_length=DOC_ID_MAX)
    title: str = Field(min_length=1)
    source: str = Field(min_length=1)
    file_type: Literal["pdf", "docx"]
    version: int = Field(default=1, ge=1)
    status: Literal["active", "superseded", "archived"] = "active"
    content_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    uploaded_by: str = Field(min_length=1)
    uploaded_at: str = Field(default_factory=_now)
    chunk_count: int = Field(default=0, ge=0)
    # Processing state shown on the Documents page. "failed" with an error never means the
    # previous good version was removed: it stays current until a replacement succeeds.
    state: Literal["processing", "ready", "failed"] = "ready"
    error: str | None = None
    labels: Labels = Field(default_factory=Labels)
    label_source: dict[str, Literal["llm", "human"]] = {}
    processing_log: list[str] = []

    @property
    def missing_labels(self) -> list[str]:
        """Single-value labels not set. Without awaab_phase the phase filter (F11) matches
        none of the document's chunks, so no answer can cite it."""
        return [f for f in SINGLE if getattr(self.labels, f) is None]

    @property
    def needs_label_review(self) -> bool:
        """True until every single-value label is set."""
        return bool(self.missing_labels)
