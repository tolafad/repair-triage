"""tools/build_kb.py: the Riverside policy is split into one file per section."""
import importlib.util
from pathlib import Path

from app.kb import source_name

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("build_kb", ROOT / "tools" / "build_kb.py")
build_kb = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build_kb)

POLICY = (ROOT / "kb" / "riverside-homes-repairs-policy.md").read_text(encoding="utf-8")


def test_one_file_per_section():
    files = build_kb.split_policy(POLICY)
    assert len(files) == 15
    assert files[0][0].startswith("riverside-RHP-01-") and files[-1][0].startswith("riverside-RHP-15-")


def test_each_section_carries_the_policy_name_and_only_its_own_text():
    files = dict(build_kb.split_policy(POLICY))
    rhp13 = next(c for n, c in files.items() if n.startswith("riverside-RHP-13-"))
    assert rhp13.startswith("# Riverside Homes repairs policy (fictional")
    assert "light bulbs" in rhp13
    assert "## RHP-14" not in rhp13 and "## RHP-12" not in rhp13


def test_sections_are_small_enough_to_be_one_passage_each():
    assert all(len(content) < 2000 for _, content in build_kb.split_policy(POLICY))


def test_build_copies_pdfs_and_writes_sections(tmp_path):
    written = build_kb.build(ROOT / "kb", tmp_path / "kb")
    assert sum(p.suffix == ".pdf" for p in written) == 3
    assert sum(p.suffix == ".md" for p in written) == 15


def test_source_name_for_a_section_file():
    assert source_name("s3://b/kb/riverside/riverside-RHP-13-tenant-responsibilities.md") == \
        "Riverside Homes repairs policy, RHP-13"


def test_rebuild_removes_old_files_but_keeps_folders(tmp_path):     # OneDrive lock, 10 Nov
    src = tmp_path / "kb"
    (src / "govuk").mkdir(parents=True)
    (src / "govuk" / "a.pdf").write_bytes(b"%PDF")
    (src / "riverside-homes-repairs-policy.md").write_text("## RHP-1 Purpose\nText\n", encoding="utf-8")
    out = tmp_path / "build"
    build_kb.build(src, out)
    stale = out / "riverside" / "riverside-RHP-99-old.md"
    stale.write_text("old")
    build_kb.build(src, out)
    assert not stale.exists() and (out / "govuk" / "a.pdf").exists()
