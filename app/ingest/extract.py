"""Turn an uploaded PDF or DOCX into Markdown (F6).

- The file type comes from the bytes (magic numbers), never from the file name.
- DOCX is read with the standard library: a .docx is a zip holding word/document.xml
  (paragraphs, tables) and word/styles.xml (style names). python-docx is not used
  because its lxml dependency is blocked by Smart App Control on the dev laptop
  (docs/PLAN-final.md section 9).
- An upload is untrusted XML. Word never writes a DTD, so any DTD is refused (a quick byte
  search, then the parser itself refuses a DOCTYPE in any encoding): this blocks external entities and entity-expansion bombs. Each XML part
  is also size-capped, so a zip bomb can't exhaust memory.
- PDF text comes from pypdf, one block per page with a "<!-- page N -->" marker, so
  later chunks can cite page numbers. A PDF with no text layer is rejected.

Every failure is an ExtractionError with a message an officer can act on.
"""
from __future__ import annotations

import hashlib
import io
import re
import zipfile
from dataclasses import dataclass, field
from typing import Literal
from xml.etree import ElementTree as ET

from pypdf import PdfReader

FileType = Literal["pdf", "docx"]

MAX_XML_BYTES = 20 * 1024 * 1024  # 20 MB of XML is far beyond any policy document

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_DTD = re.compile(rb"<!(DOCTYPE|ENTITY)", re.IGNORECASE)
_HEADING = re.compile(r"^heading ?(\d)$")  # a style name is "heading 1"; a bare style ID is "heading1"
_DTD_MESSAGE = "The Word file contains a DTD, which Word never writes; refused for safety."


class ExtractionError(Exception):
    """The file can't be turned into text; the message is shown to the officer."""


class _NoDoctype(ET.TreeBuilder):
    """Refuses any DOCTYPE as the parser meets it, whatever the file's encoding (the byte
    search in _read_xml cannot see a UTF-16 DOCTYPE; docs/test-plan.md AC1)."""

    def doctype(self, name, pubid, system):
        raise ExtractionError(_DTD_MESSAGE)


@dataclass(frozen=True)
class Page:
    number: int
    text: str


@dataclass(frozen=True)
class Extracted:
    file_type: FileType
    markdown: str
    sha256: str
    pages: tuple[Page, ...] = field(default=())  # PDF only


def detect_type(data: bytes) -> FileType:
    if not data:
        raise ExtractionError("The file is empty.")
    if data.startswith(b"%PDF-"):
        return "pdf"
    if data.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                if "word/document.xml" in z.namelist():
                    return "docx"
        except zipfile.BadZipFile as exc:
            raise ExtractionError("The file could not be read: it looks like a damaged zip or Word file.") from exc
    raise ExtractionError("Unsupported file type: upload a PDF or a Word (.docx) file.")


def extract(data: bytes, filename: str | None = None) -> Extracted:
    """Extract Markdown from PDF or DOCX bytes. `filename` is for messages only."""
    file_type = detect_type(data)
    sha = hashlib.sha256(data).hexdigest()
    try:
        if file_type == "pdf":
            pages = _pdf_pages(data)
            return Extracted("pdf", pdf_markdown(pages), sha, tuple(pages))
        return Extracted("docx", _docx_markdown(data), sha)
    except ExtractionError as exc:
        if filename:
            raise ExtractionError(f"{filename}: {exc}") from exc
        raise


# --- PDF --------------------------------------------------------------------------------


def _pdf_pages(data: bytes) -> list[Page]:
    try:
        reader = PdfReader(io.BytesIO(data), strict=False)
        if reader.is_encrypted and not reader.decrypt(""):
            raise ExtractionError("The PDF is password-protected. Upload an unprotected copy.")
        pages = [Page(i, (page.extract_text() or "").strip()) for i, page in enumerate(reader.pages, start=1)]
    except ExtractionError:
        raise
    except Exception as exc:  # pypdf raises many error types for damaged files
        raise ExtractionError("The PDF could not be read: it may be damaged.") from exc
    if not pages:
        raise ExtractionError("The PDF could not be read: it has no pages.")
    if not any(p.text for p in pages):
        raise ExtractionError(
            "This PDF has no text layer (it may be scanned). Upload a text PDF or a Word file."
        )
    return pages


_NUMBERED = re.compile(r"^(\d{1,2}(?:\.\d{1,2}){0,2})\.?\s+([A-Z‘“'\"(].{0,99})$")
_PARENT_MAX = 60
_CONTENTS = re.compile(r"^(table of )?contents$", re.IGNORECASE)
_MAX_JUMP = 3  # a top-level number may skip ahead this far (a wrapped title can be missed)
_CONTENTS_DENSITY = 0.7


def _is_parent_title(line: str) -> bool:
    """A short unnumbered title such as 'Damp and mould' (not a sentence fragment)."""
    return (
        2 <= len(line) <= _PARENT_MAX
        and line[0].isupper()
        and line[-1] not in ".,;:"
        and not _NUMBERED.match(line)
        and not _CONTENTS.match(line)
    )


def pdf_markdown(pages: list[Page]) -> str:
    """Page text to Markdown, guessing headings (PDFs carry no heading styles).

    Rules (docs/test-plan.md section I): a numbered title ('1.4 Who…') is a heading
    when its top number continues the numbering (up to _MAX_JUMP ahead), so list
    items restarting at '1.' stay text; the numbered list after a 'Contents' line,
    and pages that are mostly numbered lines, are left as text; a short unnumbered
    line right before a '1.' title is a parent heading (the hazard name in the
    triage guide) and restarts the numbering under it.
    """
    top = 0           # current top-level section number
    under_parent = False
    out_pages: list[list[str]] = []
    last: tuple[list[str], int] | None = None  # previous plain line, possibly on an earlier page

    for page in pages:
        lines = [re.sub(r"\s+", " ", l).strip() for l in page.text.splitlines()]
        lines = [l for l in lines if l]
        numbered = sum(1 for l in lines if _NUMBERED.match(l))
        is_contents = len(lines) >= 5 and numbered >= _CONTENTS_DENSITY * len(lines)
        in_contents_list = False
        out: list[str] = []
        for line in lines:
            # A wrapped title: the line after a heading starts lower-case and is short.
            if out and out[-1].startswith("#") and line[0].islower() and len(line) <= _PARENT_MAX:
                out[-1] += " " + line
                continue
            if _CONTENTS.match(line):
                in_contents_list = True
                out.append(line)
                last = None
                continue
            m = None if is_contents else _NUMBERED.match(line)
            if in_contents_list:
                if m:
                    out.append(line)
                    continue
                in_contents_list = False
            if m:
                parts = [int(x) for x in m.group(1).split(".")]
                n, depth = parts[0], len(parts)
                if depth == 1 and n == 1 and last and _is_parent_title(last[0][last[1]]):
                    page_lines, i = last
                    page_lines[i] = "# " + page_lines[i]
                    under_parent, top = True, 1
                    out.append("#" * (depth + 1) + " " + line)
                    last = None
                    continue
                if (depth == 1 and top < n <= top + _MAX_JUMP) or (depth > 1 and n in (top, top + 1)):
                    top = n
                    out.append("#" * (depth + under_parent) + " " + line)
                    last = None
                    continue
            out.append(line)
            last = (out, len(out) - 1)
        out_pages.append(out)

    blocks = []
    for page, out in zip(pages, out_pages):
        text = "\n".join(f"\n{l}\n" if l.startswith("#") else l for l in out)
        blocks.append(f"<!-- page {page.number} -->\n\n{text.strip()}")
    return re.sub(r"\n{3,}", "\n\n", "\n\n".join(blocks))


# --- DOCX -------------------------------------------------------------------------------


def _read_xml(z: zipfile.ZipFile, name: str) -> ET.Element | None:
    if name not in z.namelist():
        return None
    with z.open(name) as f:
        raw = f.read(MAX_XML_BYTES + 1)  # don't trust the size the zip claims
    if len(raw) > MAX_XML_BYTES:
        raise ExtractionError("The Word file is too large to process.")
    if _DTD.search(raw):
        raise ExtractionError(_DTD_MESSAGE)
    try:
        parser = ET.XMLParser(target=_NoDoctype())
        parser.feed(raw)
        return parser.close()
    except ET.ParseError as exc:
        raise ExtractionError("The Word file could not be read: its XML is damaged.") from exc


def _style_names(styles: ET.Element | None) -> dict[str, str]:
    """styleId -> lower-case style name. Names are stable across Word languages; IDs aren't."""
    if styles is None:
        return {}
    names = {}
    for s in styles.iter(f"{_W}style"):
        name = s.find(f"{_W}name")
        if name is not None:
            names[s.get(f"{_W}styleId", "")] = name.get(f"{_W}val", "").lower()
    return names


def _docx_markdown(data: bytes) -> str:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            doc = _read_xml(z, "word/document.xml")
            names = _style_names(_read_xml(z, "word/styles.xml"))
    except zipfile.BadZipFile as exc:
        raise ExtractionError("The file could not be read: it looks like a damaged Word file.") from exc
    body = doc.find(f"{_W}body") if doc is not None else None
    if body is None:
        raise ExtractionError("The Word file has no document body.")

    blocks: list[tuple[str, str]] = []  # (kind, markdown); kind is "list" or "block"
    _walk(body, names, blocks)

    out: list[str] = []
    for i, (kind, text) in enumerate(blocks):
        if i:
            out.append("\n" if kind == "list" and blocks[i - 1][0] == "list" else "\n\n")
        out.append(text)
    return "".join(out).strip()


def _walk(parent: ET.Element, names: dict[str, str], blocks: list[tuple[str, str]]) -> None:
    for el in parent:
        if el.tag == f"{_W}p":
            block = _paragraph(el, names)
            if block:
                blocks.append(block)
        elif el.tag == f"{_W}tbl":
            md = _table(el)
            if md:
                blocks.append(("block", md))
        elif el.tag == f"{_W}sdt":  # content control: its text sits in sdtContent
            content = el.find(f"{_W}sdtContent")
            if content is not None:
                _walk(content, names, blocks)


def _text(p: ET.Element) -> str:
    parts = []
    for el in p.iter():
        if el.tag == f"{_W}t":  # deleted tracked changes use w:delText, so they're skipped
            parts.append(el.text or "")
        elif el.tag == f"{_W}tab":
            parts.append(" ")
        elif el.tag in (f"{_W}br", f"{_W}cr"):
            parts.append("\n")
    return re.sub(r"[ \t]+", " ", "".join(parts)).strip()


def _paragraph(p: ET.Element, names: dict[str, str]) -> tuple[str, str] | None:
    text = _text(p)
    if not text:
        return None
    ppr = p.find(f"{_W}pPr")
    style_id = ""
    numbered = False
    if ppr is not None:
        ps = ppr.find(f"{_W}pStyle")
        style_id = ps.get(f"{_W}val", "") if ps is not None else ""
        numbered = ppr.find(f"{_W}numPr") is not None
    name = names.get(style_id, style_id.lower())

    level = 1 if name == "title" else None
    if m := _HEADING.match(name):
        level = int(m.group(1))
    if level:
        return ("block", "#" * level + " " + text.replace("\n", " "))
    if numbered or name.startswith("list"):
        return ("list", "- " + text.replace("\n", " "))
    return ("block", text)


def _cell(tc: ET.Element) -> str:
    paras = [_text(p) for p in tc.iter(f"{_W}p")]
    text = "<br>".join(t for t in paras if t)
    return text.replace("|", "\\|").replace("\n", "<br>")


def _table(tbl: ET.Element) -> str:
    rows = [[_cell(tc) for tc in tr.findall(f"{_W}tc")] for tr in tbl.findall(f"{_W}tr")]
    rows = [r for r in rows if any(r)]
    if not rows:
        return ""
    width = max(len(r) for r in rows)
    rows = [r + [""] * (width - len(r)) for r in rows]
    lines = ["| " + " | ".join(rows[0]) + " |", "|" + "---|" * width]
    lines += ["| " + " | ".join(r) + " |" for r in rows[1:]]
    return "\n".join(lines)
