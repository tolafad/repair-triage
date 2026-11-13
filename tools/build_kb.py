"""Build the Knowledge Base upload folder (build/kb) from kb/.

- GOV.UK PDFs are copied as they are.
- The Riverside policy is split into one file per section (RHP-1 ... RHP-15).

Why: on 8 Nov the whole Markdown policy was stored as ONE 8,043-character chunk while
the PDFs were split into ~1,000-character chunks, so every Riverside citation pointed
at the entire policy. One file per section makes each section its own passage and
lets a citation name the section, whatever Bedrock does with Markdown.

    uv run python tools/build_kb.py          # called by infra/deploy-kb.ps1
"""
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "kb"
BUILD = ROOT / "build" / "kb"
POLICY = "riverside-homes-repairs-policy.md"
SECTION = re.compile(r"^## (RHP-(\d+)) (.+)$", re.MULTILINE)


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def split_policy(markdown: str) -> list[tuple[str, str]]:
    """[(file name, content)] — one per '## RHP-n Title' section."""
    version = re.search(r"^Policy reference:.*$", markdown, re.MULTILINE)
    header = ("# Riverside Homes repairs policy (fictional organisation, course sample data)\n"
              + (version.group(0) + "\n" if version else ""))
    matches = list(SECTION.finditer(markdown))
    if not matches:
        raise ValueError("No '## RHP-n' sections found in the policy")
    files = []
    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(markdown)
        body = markdown[m.start():end].strip().rstrip("-").strip()
        name = f"riverside-RHP-{int(m.group(2)):02d}-{slug(m.group(3))}.md"
        files.append((name, f"{header}\n{body}\n"))
    return files


def build(source: Path = SOURCE, build_dir: Path = BUILD) -> list[Path]:
    # Delete old files, but keep the folders: in a OneDrive folder Windows can refuse to remove
    # a directory that sync still holds ("Access is denied", 10 Nov). Deleting the files is
    # enough for "s3 sync --delete" to remove anything no longer built.
    if build_dir.exists():
        for old in build_dir.rglob("*"):
            if old.is_file():
                old.unlink()
    (build_dir / "govuk").mkdir(parents=True, exist_ok=True)
    (build_dir / "riverside").mkdir(parents=True, exist_ok=True)
    written = []
    for pdf in sorted((source / "govuk").glob("*.pdf")):
        written.append(Path(shutil.copy2(pdf, build_dir / "govuk" / pdf.name)))
    for name, content in split_policy((source / POLICY).read_text(encoding="utf-8")):
        path = build_dir / "riverside" / name
        path.write_text(content, encoding="utf-8")
        written.append(path)
    return written


if __name__ == "__main__":
    files = build()
    for f in files:
        print(f"  {f.relative_to(ROOT)}  ({f.stat().st_size:,} bytes)")
    print(f"{len(files)} files in {BUILD.relative_to(ROOT)}")
    sys.exit(0 if files else 1)
