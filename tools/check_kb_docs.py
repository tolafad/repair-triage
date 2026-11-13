"""Check every knowledge-base document has extractable text before it is uploaded.

A PDF saved with "Microsoft: Print to PDF" is pages of pictures: the Bedrock
Knowledge Base ingests it, reports the sync as complete, and indexes nothing.
This script fails loudly instead.

    uv run --with pypdf python tools/check_kb_docs.py            # checks kb/
    uv run --with pypdf python tools/check_kb_docs.py some/dir
"""
import sys
from pathlib import Path

from pypdf import PdfReader

MIN_WORDS_PER_PAGE = 50  # a real guidance page has hundreds


def check_pdf(path):
    reader = PdfReader(path)
    pages = len(reader.pages)
    words = sum(len((p.extract_text() or "").split()) for p in reader.pages)
    producer = (reader.metadata or {}).get("/Producer", "unknown")
    ok = pages > 0 and words / pages >= MIN_WORDS_PER_PAGE
    return ok, f"{pages} pages, {words} words, producer: {producer}"


def check_text(path):
    words = len(path.read_text(encoding="utf-8").split())
    return words >= MIN_WORDS_PER_PAGE, f"{words} words"


def main():
    root = Path(sys.argv[1] if len(sys.argv) > 1 else "kb")
    files = sorted(p for p in root.rglob("*") if p.suffix.lower() in {".pdf", ".md", ".txt", ".html"}
                   and p.name.lower() != "readme.md")
    if not files:
        sys.exit(f"No knowledge-base documents found under {root}")
    failed = 0
    for f in files:
        ok, detail = check_pdf(f) if f.suffix.lower() == ".pdf" else check_text(f)
        print(f"{'OK  ' if ok else 'FAIL'}  {f}  ({detail})")
        failed += not ok
    if failed:
        sys.exit(f"\n{failed} document(s) have little or no extractable text. "
                 "Re-save PDFs with the browser's 'Save as PDF', not 'Microsoft Print to PDF'.")
    print("\nAll documents have extractable text.")


if __name__ == "__main__":
    main()
