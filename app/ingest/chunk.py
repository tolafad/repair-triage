"""Split a document's Markdown into chunks (F8) with stable IDs (F9).

Adapted from the class lab's chunking.py (heading strategy): split by heading first,
then by size inside long sections. Differences, and why:
- each chunk keeps its heading path ("RHP-4 Priority categories",
  "Damp and mould > 1. Definition"): it is part of the embedding input, so a chunk
  is found by its section's meaning, and it makes citations readable;
- each chunk keeps the page its text starts on, for PDF citations;
- a heading with no body only extends the path (the lab glued it to the next body);
- a table too long for one chunk is split between rows, and every chunk of it starts
  with the table's header row (so a row is never cut and never loses its column names);
- the size splitter is ours, not LangChain's: it packs whole paragraphs, then lines,
  then words, so no word is ever cut, and repeats ~`overlap` characters of the
  previous chunk at a word boundary.

Chunk ID = SHA-256 of the embedding input (heading path + text). Unchanged text
under an unchanged heading keeps its ID across versions, so it is never re-embedded
(R6); any edit gives a new ID.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

SIZE = 1000
OVERLAP = 150

_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
_PAGE = re.compile(r"^<!-- page (\d+) -->$")
_TABLE_RULE = re.compile(r"^\|(\s*:?-+:?\s*\|)+\s*$")  # the |---|---| line under a header row


@dataclass(frozen=True)
class Chunk:
    index: int
    heading_path: tuple[str, ...]
    text: str
    page: int | None

    @property
    def embedding_input(self) -> str:
        if not self.heading_path:
            return self.text
        return " > ".join(self.heading_path) + "\n\n" + self.text

    @property
    def chunk_id(self) -> str:
        return hashlib.sha256(self.embedding_input.encode("utf-8")).hexdigest()


@dataclass
class _Unit:
    sep: str           # what joins it to the previous unit: "\n\n", "\n" or " "
    text: str
    page: int | None
    header: str | None = None   # a table row's header (header row + rule line), repeated on each chunk


def chunk_markdown(markdown: str, size: int = SIZE, overlap: int = OVERLAP) -> list[Chunk]:
    if not 0 <= overlap < size // 2:
        raise ValueError("Require 0 <= overlap < size / 2")

    chunks: list[Chunk] = []
    seen: set[str] = set()

    def emit(path: tuple[str, ...], units: list[_Unit]) -> None:
        for text, page in _pack(_split_units(units, size - overlap), size, overlap):
            c = Chunk(len(chunks), path, text, page)
            if c.chunk_id not in seen:  # exact duplicate within the document
                seen.add(c.chunk_id)
                chunks.append(c)

    stack: list[tuple[int, str]] = []
    units: list[_Unit] = []
    para: list[str] = []
    para_page: int | None = None
    page: int | None = None

    def close_para() -> None:
        nonlocal para, para_page
        if para:
            units.append(_Unit("\n\n", "\n".join(para), para_page))
        para, para_page = [], None

    for raw in markdown.splitlines():
        line = raw.rstrip()
        if m := _PAGE.match(line.strip()):
            close_para()
            page = int(m.group(1))
        elif m := _HEADING.match(line):
            close_para()
            if units:
                emit(tuple(t for _, t in stack), units)
                units = []
            level = len(m.group(1))
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, m.group(2)))
        elif not line.strip():
            close_para()
        else:
            if not para:
                para_page = page
            para.append(line)
    close_para()
    if units:
        emit(tuple(t for _, t in stack), units)
    return chunks


def _split_units(units: list[_Unit], limit: int) -> list[_Unit]:
    """Break any unit longer than `limit` into lines, then words, keeping its page."""
    out: list[_Unit] = []
    for u in units:
        if len(u.text) <= limit:
            out.append(u)
            continue
        lines = u.text.split("\n")
        if len(lines) > 2 and all(l.startswith("|") for l in lines) and _TABLE_RULE.match(lines[1]):
            header = "\n".join(lines[:2])
            out.append(_Unit(u.sep, header, u.page))
            for row in lines[2:]:
                if len(row) <= limit:
                    out.append(_Unit("\n", row, u.page, header))
                else:  # a single row longer than a chunk: cut at words, as for any long line
                    out.extend(_split_units([_Unit("\n", row, u.page)], limit))
            continue
        for i, line in enumerate(u.text.split("\n")):
            sep = u.sep if i == 0 else "\n"
            if len(line) <= limit:
                out.append(_Unit(sep, line, u.page))
                continue
            piece = ""
            for word in line.split():
                if piece and len(piece) + 1 + len(word) > limit:
                    out.append(_Unit(sep, piece, u.page))
                    sep, piece = " ", word
                else:
                    piece = f"{piece} {word}" if piece else word
            if piece:
                out.append(_Unit(sep, piece, u.page))
    return out


def _tail(text: str, overlap: int) -> str:
    """The last ~`overlap` characters of text, starting at a word boundary."""
    if overlap == 0 or len(text) <= overlap:
        return "" if overlap == 0 else text
    tail = text[-overlap:]
    if not text[-overlap - 1].isspace():
        cut = re.search(r"\s", tail)
        tail = tail[cut.end():] if cut else ""
    return tail.lstrip()


def _pack(units: list[_Unit], size: int, overlap: int) -> list[tuple[str, int | None]]:
    """Greedily fill chunks up to `size`; each new chunk starts with the previous tail."""
    result: list[tuple[str, int | None]] = []
    text, page, fresh = "", None, False  # fresh: text holds new units, not just overlap
    for u in units:
        if text and len(text) + len(u.sep) + len(u.text) > size:
            if fresh:
                result.append((text, page))
            # A table row starts the next chunk with its header; anything else with the overlap.
            text, page, fresh = (u.header or _tail(text, overlap)), None, False
            if len(text) + len(u.sep) + len(u.text) > size:
                text = ""
        if page is None:
            page = u.page
        text = f"{text}{u.sep}{u.text}" if text else u.text
        fresh = True
    if fresh and text.strip():
        result.append((text, page))
    return result
