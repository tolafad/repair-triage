"""Section H of docs/test-plan.md: turning an uploaded PDF or DOCX into Markdown.

Test files are built in code (a DOCX is a zip of XML; a PDF is written by hand),
so no binary fixtures are committed. H12 runs on the real documents in kb/.
"""
import hashlib
import io
import zipfile
from pathlib import Path

import pytest
from pypdf import PdfWriter

from app.ingest.extract import ExtractionError, detect_type, extract

KB = Path(__file__).resolve().parents[2] / "kb"

# --- helpers: build test documents -------------------------------------------------

W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'

STYLES = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:styles {W}>
  <w:style w:type="paragraph" w:styleId="Title"><w:name w:val="Title"/></w:style>
  <w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/></w:style>
  <w:style w:type="paragraph" w:styleId="Heading2"><w:name w:val="heading 2"/></w:style>
  <w:style w:type="paragraph" w:styleId="Heading3"><w:name w:val="heading 3"/></w:style>
  <w:style w:type="paragraph" w:styleId="ListParagraph"><w:name w:val="List Paragraph"/></w:style>
</w:styles>"""


def para(text: str, style: str | None = None, numbered: bool = False) -> str:
    ppr = ""
    if style or numbered:
        inner = f'<w:pStyle w:val="{style}"/>' if style else ""
        if numbered:
            inner += '<w:numPr><w:ilvl w:val="0"/><w:numId w:val="1"/></w:numPr>'
        ppr = f"<w:pPr>{inner}</w:pPr>"
    return f"<w:p>{ppr}<w:r><w:t xml:space=\"preserve\">{text}</w:t></w:r></w:p>"


def table(rows: list[list[str]]) -> str:
    trs = "".join(
        "<w:tr>" + "".join(f"<w:tc>{para(c)}</w:tc>" for c in row) + "</w:tr>" for row in rows
    )
    return f"<w:tbl>{trs}</w:tbl>"


def make_docx(body: str, prolog: str = "", styles: str = STYLES) -> bytes:
    doc = f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>{prolog}<w:document {W}><w:body>{body}</w:body></w:document>'
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        # A fixed timestamp: writestr() with a name stamps the current time (2-second steps), so
        # two calls could differ by a byte and tests that compare file hashes would fail at random.
        for name, content in (("[Content_Types].xml", "<Types/>"), ("word/document.xml", doc),
                              ("word/styles.xml", styles)):
            z.writestr(zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0)), content)
    return buf.getvalue()


def make_pdf(pages: list[str]) -> bytes:
    """A minimal valid PDF with one line of Helvetica text per page."""
    n = len(pages)
    objs = ["<< /Type /Catalog /Pages 2 0 R >>"]
    kids = " ".join(f"{4 + 2 * i} 0 R" for i in range(n))
    objs.append(f"<< /Type /Pages /Kids [{kids}] /Count {n} >>")
    objs.append("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    for i, text in enumerate(pages):
        stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET"
        objs.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {5 + 2 * i} 0 R >>"
        )
        objs.append(f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream")
    out = b"%PDF-1.4\n"
    offsets = []
    for num, body in enumerate(objs, start=1):
        offsets.append(len(out))
        out += f"{num} 0 obj\n{body}\nendobj\n".encode("latin-1")
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return out


def blank_pdf() -> bytes:
    w = PdfWriter()
    w.add_blank_page(width=612, height=792)
    buf = io.BytesIO()
    w.write(buf)
    return buf.getvalue()


# --- H1 to H5: DOCX ------------------------------------------------------------------


def test_h1_docx_headings_and_paragraphs_in_order():
    data = make_docx(
        para("Repairs Policy", "Heading1")
        + para("First paragraph.")
        + para("Scope", "Heading2")
        + para("Second paragraph.")
    )
    result = extract(data)
    assert result.file_type == "docx"
    assert result.markdown == "# Repairs Policy\n\nFirst paragraph.\n\n## Scope\n\nSecond paragraph."


def test_h2_title_and_heading3_levels():
    md = extract(make_docx(para("The Title", "Title") + para("Deep", "Heading3"))).markdown
    assert md == "# The Title\n\n### Deep"


def test_h2_heading_found_by_style_name_not_id():
    # Word in another language gives the style a different ID; the name is what counts.
    styles = STYLES.replace('w:styleId="Heading2"', 'w:styleId="berschrift2"')
    md = extract(make_docx(para("Umfang", "berschrift2"), styles=styles)).markdown
    assert md == "## Umfang"


def test_h3_table_becomes_markdown_table():
    md = extract(make_docx(table([["Priority", "Timescale", "Rule"], ["P1", "24 hours", "RHP-5"]]))).markdown
    assert md == "| Priority | Timescale | Rule |\n|---|---|---|\n| P1 | 24 hours | RHP-5 |"


def test_h3_table_cell_with_two_paragraphs_and_a_pipe():
    cell = "<w:tc>" + para("Line one") + para("a | b") + "</w:tc>"
    body = f"<w:tbl><w:tr>{cell}</w:tr><w:tr><w:tc>{para('x')}</w:tc></w:tr></w:tbl>"
    md = extract(make_docx(body)).markdown
    assert md.splitlines()[0] == "| Line one<br>a \\| b |"


def test_h4_runs_tabs_and_breaks_joined():
    body = (
        "<w:p><w:r><w:t>Black </w:t></w:r><w:r><w:t>mould</w:t></w:r>"
        "<w:r><w:tab/><w:t>on wall</w:t><w:br/><w:t>bedroom</w:t></w:r></w:p>"
    )
    assert extract(make_docx(body)).markdown == "Black mould on wall\nbedroom"


def test_h4_deleted_tracked_changes_are_ignored():
    body = '<w:p><w:r><w:t>Keep</w:t></w:r><w:del><w:r><w:delText> gone</w:delText></w:r></w:del></w:p>'
    assert extract(make_docx(body)).markdown == "Keep"


def test_h5_list_items_by_numbering_or_style():
    body = para("Damp", numbered=True) + para("Mould", "ListParagraph") + para("Normal text")
    assert extract(make_docx(body)).markdown == "- Damp\n- Mould\n\nNormal text"


def test_empty_paragraphs_are_dropped():
    assert extract(make_docx(para("A") + "<w:p/>" + para("B"))).markdown == "A\n\nB"


# --- H6, H7: PDF ---------------------------------------------------------------------


def test_h6_pdf_text_from_every_page_with_page_markers():
    result = extract(make_pdf(["Significant hazard guidance", "Emergency hazard guidance"]))
    assert result.file_type == "pdf"
    assert [p.number for p in result.pages] == [1, 2]
    assert "Significant hazard guidance" in result.pages[0].text
    assert result.markdown.index("<!-- page 1 -->") < result.markdown.index("Significant")
    assert result.markdown.index("<!-- page 2 -->") < result.markdown.index("Emergency")


def test_h7_pdf_with_no_text_is_rejected_clearly():
    with pytest.raises(ExtractionError, match="no text layer"):
        extract(blank_pdf())


# --- H8 to H11: bad and hostile input ------------------------------------------------


@pytest.mark.parametrize(
    "data, message",
    [
        (b"", "empty"),
        (b"hello, this is not a document", "Unsupported file type"),
        (b"%PDF-1.4\nthis is not really a pdf", "could not be read"),
        (b"PK\x03\x04 broken zip", "could not be read"),
    ],
    ids=["empty", "plain-text", "corrupt-pdf", "corrupt-zip"],
)
def test_h8_bad_files_raise_extraction_error(data, message):
    with pytest.raises(ExtractionError, match=message):
        extract(data)


def test_h8_zip_without_word_document_is_rejected():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("hello.txt", "hi")
    with pytest.raises(ExtractionError, match="Unsupported file type"):
        extract(buf.getvalue())


def test_h9_type_comes_from_content_not_filename():
    pdf = make_pdf(["Hello"])
    assert detect_type(pdf) == "pdf"
    assert extract(pdf, filename="policy.docx").file_type == "pdf"
    assert detect_type(make_docx(para("x"))) == "docx"


def test_h10_external_entity_is_refused():
    prolog = '<!DOCTYPE w:document [<!ENTITY xxe SYSTEM "file:///C:/Windows/win.ini">]>'
    data = make_docx(para("&xxe;"), prolog=prolog)
    with pytest.raises(ExtractionError, match="DTD"):
        extract(data)


def test_h10_entity_expansion_bomb_is_refused():
    prolog = (
        '<!DOCTYPE lolz [<!ENTITY a "aaaaaaaaaa">'
        '<!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;&a;&a;">'
        '<!ENTITY c "&b;&b;&b;&b;&b;&b;&b;&b;&b;&b;">]>'
    )
    with pytest.raises(ExtractionError, match="DTD"):
        extract(make_docx(para("&c;"), prolog=prolog))


def test_h10_oversized_document_xml_is_refused(monkeypatch):
    import app.ingest.extract as mod

    monkeypatch.setattr(mod, "MAX_XML_BYTES", 100)
    with pytest.raises(ExtractionError, match="too large"):
        extract(make_docx(para("x" * 200)))


def test_h11_same_bytes_give_same_hash():
    data = make_docx(para("Same file"))
    first, second = extract(data), extract(data)
    assert first.sha256 == second.sha256 == hashlib.sha256(data).hexdigest()
    assert extract(make_docx(para("Changed"))).sha256 != first.sha256


# --- H12: the real documents -----------------------------------------------------------


def _real(pattern: str) -> Path:
    found = sorted(KB.glob(pattern))
    if not found:
        pytest.skip(f"{pattern} not in kb/")
    return found[0]


def test_h12_real_policy_docx():
    md = extract(_real("*.docx").read_bytes()).markdown
    assert md.startswith("# ")
    assert "\n## " in md
    for n in range(1, 16):
        assert f"RHP-{n}" in md, f"RHP-{n} missing"
    assert "\n- " in md
    assert "|---|" in md


@pytest.mark.parametrize(
    "name, phrase",
    [
        ("awaabs-law-phase-1-guidance.pdf", "significant hazard"),
        ("awaabs-law-phase-2-guidance.pdf", "hazard"),
        ("awaabs-law-phase-2-hazards-triage.pdf", "hazard"),
    ],
)
def test_h12_real_govuk_pdfs(name, phrase):
    result = extract(_real(f"govuk/{name}").read_bytes())
    with_text = [p for p in result.pages if p.text.strip()]
    assert len(with_text) >= 0.9 * len(result.pages)
    assert phrase in result.markdown.lower()
    assert "<!-- page 1 -->" in result.markdown


# --- AC: faults found in the 15 Dec review (docs/test-plan.md section AC) ----------------------------


def _docx_with_parts(document: bytes, styles: bytes | None = None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml", document)
        if styles is not None:
            z.writestr("word/styles.xml", styles)
    return buf.getvalue()


def _utf16(xml: str) -> bytes:
    return b"\xff\xfe" + xml.encode("utf-16-le")


@pytest.mark.parametrize("which", ["document", "styles"])
def test_ac1_utf16_dtd_is_refused(which):
    dtd = '<?xml version="1.0" encoding="UTF-16"?><!DOCTYPE w:document [<!ENTITY a "EXPANDED">]>'
    plain_doc = f'<w:document {W}><w:body><w:p><w:r><w:t>x</w:t></w:r></w:p></w:body></w:document>'
    plain_styles = f'<w:styles {W}/>'
    if which == "document":
        data = _docx_with_parts(_utf16(dtd + plain_doc.replace("<w:t>x", "<w:t>x &a; y")), STYLES.encode())
    else:
        data = _docx_with_parts(plain_doc.encode(), _utf16(dtd + plain_styles))
    with pytest.raises(ExtractionError, match="DTD"):
        extract(data)


def test_ac2_headings_survive_a_missing_styles_part():
    doc = f'<w:document {W}><w:body>{para("Policy", "Heading1")}{para("Text")}</w:body></w:document>'
    assert extract(_docx_with_parts(doc.encode())).markdown == "# Policy\n\nText"


def test_ac3_ordinary_utf8_docx_still_extracts():
    assert extract(make_docx(para("Policy", "Heading1") + para("Text"))).markdown == "# Policy\n\nText"
