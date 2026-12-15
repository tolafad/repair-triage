"""Section I of docs/test-plan.md: PDF headings (I1 to I5) and chunking (I6 to I12)."""
import hashlib
import re
from pathlib import Path

import pytest

from app.ingest.chunk import Chunk, chunk_markdown
from app.ingest.extract import Page, extract, pdf_markdown

KB = Path(__file__).resolve().parents[2] / "kb"


def headings(md: str) -> list[str]:
    return [line for line in md.splitlines() if line.startswith("#")]


def body(n_words: int, word: str = "word") -> str:
    return " ".join(f"{word}{i}" for i in range(n_words))


# --- I1 to I5: PDF headings ------------------------------------------------------------


def test_i1_numbered_titles_become_headings_by_depth():
    md = pdf_markdown([Page(1, "1 Introduction\nSome text.\n1.1 Context\nMore.\n1.1.1 Example\nEnd.")])
    assert headings(md) == ["# 1 Introduction", "## 1.1 Context", "### 1.1.1 Example"]


def test_i1_extra_spaces_and_trailing_dot_normalised():
    md = pdf_markdown([Page(1, "1. Introduction\nText.\n1.2     Who is this guidance for?\nText.")])
    assert headings(md) == ["# 1. Introduction", "## 1.2 Who is this guidance for?"]


def test_i2_sentences_starting_with_a_number_stay_text():
    md = pdf_markdown([Page(1, "1 Introduction\n24 hours\n5 working days this must be done as soon as possible")])
    assert headings(md) == ["# 1 Introduction"]
    assert "24 hours" in md


def test_i3_numbered_list_inside_a_section_stays_text():
    prose = "Landlords must investigate within the timescales set out in the regulations.\n" * 2
    text = (
        f"1 Intro\n{prose}2 Scope\n{prose}3 Triage\n{prose}4 Investigating\n{prose}"
        f"4.1 Types of investigations\n{prose}1. Standard investigations\n{prose}"
        f"2. Renewed investigations\n{prose}4.2 Next\n{prose}"
    )
    md = pdf_markdown([Page(1, text)])
    assert "## 4.1 Types of investigations" in headings(md)
    assert "## 4.2 Next" in headings(md)
    assert "1. Standard investigations" in md.splitlines()
    assert not any("Standard" in h for h in headings(md))


def test_i4_contents_page_is_left_as_text():
    contents = "Contents\n1 Introduction\n2 Scope of Awaab's Law\n3 Awareness and triage\n4 Investigating\n5 Emergency action\n6 Written summary"
    md = pdf_markdown([Page(1, contents), Page(2, "1 Introduction\nThe real section.\n2 Scope of Awaab's Law\nText.")])
    assert headings(md) == ["# 1 Introduction", "# 2 Scope of Awaab's Law"]
    assert md.index("# 1 Introduction") > md.index("<!-- page 2 -->")


def test_i5_unnumbered_hazard_name_becomes_parent_heading_across_pages():
    p1 = "Intro text about the Building Safety Act.\nDamp and mould"
    p2 = "1. Definition\nDamp is moisture.\n2. Further reading\nX.\n5. Example scenarios\nY.\nExcess cold\n1. Definition\nCold homes."
    md = pdf_markdown([Page(1, p1), Page(2, p2)])
    assert headings(md) == [
        "# Damp and mould",
        "## 1. Definition",
        "## 2. Further reading",
        "## 5. Example scenarios",  # a jump of 3 is allowed (a wrapped title can be missed)
        "# Excess cold",
        "## 1. Definition",
    ]


def test_i13_wrapped_title_joined_from_lowercase_next_line():
    page = (
        "1 Introduction\nText.\n2.2 Buildings or land for which the landlord is\nresponsible\n"
        "Landlords must act.\n2.3 Next section\nthe body starts lower-case but is a long sentence that goes on and on past sixty characters."
    )
    md = pdf_markdown([Page(1, page)])
    assert headings(md) == [
        "# 1 Introduction",
        "## 2.2 Buildings or land for which the landlord is responsible",
        "## 2.3 Next section",
    ]


def test_i5_jump_of_more_than_three_is_rejected():
    md = pdf_markdown([Page(1, "1 Introduction\nText.\n12 Other statutory requirements\nText.")])
    assert headings(md) == ["# 1 Introduction"]


def test_i4_contents_line_starts_a_list_left_as_text():
    page = "Guidance title\nContents\n1 Introduction\n2 Scope\nThe real text starts here.\n1 Introduction\nBody."
    assert headings(pdf_markdown([Page(1, page)])) == ["# 1 Introduction"]


def test_i5_sentence_ending_in_a_full_stop_is_not_promoted():
    md = pdf_markdown([Page(1, "improvement/maintenance work.\n1. Definition\nText.")])
    assert headings(md) == ["# 1. Definition"]


def test_pdf_markdown_keeps_page_markers():
    md = pdf_markdown([Page(1, "a"), Page(2, "b")])
    assert md.index("<!-- page 1 -->") < md.index("a") < md.index("<!-- page 2 -->") < md.index("b")


# --- I6 to I11: chunking -----------------------------------------------------------------


def test_i6_short_section_is_one_chunk_with_path_and_hash_id():
    chunks = chunk_markdown("# Policy\n\n## RHP-4 Priority categories\n\nP1 is an emergency.")
    assert len(chunks) == 1
    c = chunks[0]
    assert c.heading_path == ("Policy", "RHP-4 Priority categories")
    assert c.text == "P1 is an emergency."
    assert c.embedding_input == "Policy > RHP-4 Priority categories\n\nP1 is an emergency."
    assert c.chunk_id == hashlib.sha256(c.embedding_input.encode("utf-8")).hexdigest()


def _overlap(a: str, b: str) -> int:
    """Length of the longest suffix of a that starts b."""
    for k in range(min(len(a), len(b)), 0, -1):
        if b.startswith(a[-k:]):
            return k
    return 0


def _words(s: str) -> list[str]:
    return s.split()


def test_i7_long_section_packed_with_overlap_and_nothing_lost():
    paras = [body(40, f"p{i}w") for i in range(10)]  # ~10 paragraphs of ~250 chars
    md = "# Long\n\n" + "\n\n".join(paras)
    chunks = chunk_markdown(md, size=1000, overlap=150)
    assert len(chunks) >= 3
    assert all(len(c.text) <= 1000 for c in chunks)
    rebuilt = chunks[0].text
    for a, b in zip(chunks, chunks[1:]):
        k = _overlap(a.text, b.text)
        assert 100 <= k <= 150, (k, a.text[-160:], b.text[:160])
        rebuilt += " " + b.text[k:]
    assert _words(rebuilt) == _words("\n\n".join(paras))


def test_i8_one_huge_paragraph_split_at_word_boundaries():
    text = body(400)  # ~2,900 chars, no line breaks
    chunks = chunk_markdown("# H\n\n" + text, size=1000, overlap=150)
    assert len(chunks) >= 3
    words = set(_words(text))
    for c in chunks:
        assert len(c.text) <= 1000
        assert set(_words(c.text)) <= words  # no word cut in half


def test_i9_heading_without_body_only_adds_to_path():
    chunks = chunk_markdown("# A\n\n## B\n\nText under B.")
    assert [c.heading_path for c in chunks] == [("A", "B")]


def test_i9_sibling_heading_replaces_previous_in_path():
    chunks = chunk_markdown("# A\n\n## B\n\nb text\n\n## C\n\nc text\n\n# D\n\nd text")
    assert [c.heading_path for c in chunks] == [("A", "B"), ("A", "C"), ("D",)]


def test_i10_chunk_page_is_where_its_text_starts_and_markers_removed():
    md = "<!-- page 1 -->\n\n# Section\n\nfirst page text\n\n<!-- page 2 -->\n\nsecond page text\n\n# Next\n\n<!-- page 3 -->\n\nthird"
    chunks = chunk_markdown(md)
    assert [(c.heading_path, c.page) for c in chunks] == [(("Section",), 1), (("Next",), 3)]
    assert all("<!--" not in c.text for c in chunks)
    assert "second page text" in chunks[0].text


def test_i10_long_section_chunks_get_their_own_page():
    md = f"<!-- page 1 -->\n\n# S\n\n{body(130, 'a')}\n\n<!-- page 2 -->\n\n{body(130, 'b')}"
    chunks = chunk_markdown(md, size=1000, overlap=150)
    assert chunks[0].page == 1
    assert chunks[-1].page == 2


def test_i11_ids_stable_and_only_edited_section_changes():
    md = "# A\n\nalpha text\n\n# B\n\nbeta text\n\n# C\n\ngamma text"
    first = [c.chunk_id for c in chunk_markdown(md)]
    assert first == [c.chunk_id for c in chunk_markdown(md)]
    edited = [c.chunk_id for c in chunk_markdown(md.replace("beta text", "beta text, changed"))]
    assert edited[0] == first[0] and edited[2] == first[2]
    assert edited[1] != first[1]


def test_i11_same_text_under_another_heading_is_a_different_chunk():
    a, b = chunk_markdown("# A\n\nsame\n\n# B\n\nsame")
    assert a.chunk_id != b.chunk_id


def test_exact_duplicates_within_a_document_are_dropped():
    chunks = chunk_markdown("# A\n\nsame\n\nsame")
    assert len(chunks) == 1 or len({c.chunk_id for c in chunks}) == len(chunks)


def test_index_is_position_in_document():
    chunks = chunk_markdown("# A\n\na\n\n# B\n\nb")
    assert [c.index for c in chunks] == [0, 1]


def test_bad_sizes_rejected():
    with pytest.raises(ValueError):
        chunk_markdown("x", size=100, overlap=100)


# --- I12: real documents ------------------------------------------------------------------


def _real(pattern: str) -> Path:
    found = sorted(KB.glob(pattern))
    if not found:
        pytest.skip(f"{pattern} not in kb/")
    return found[0]


def test_i12_policy_docx_one_section_per_rhp():
    chunks = chunk_markdown(extract(_real("*.docx").read_bytes()).markdown)
    assert all(len(c.text) <= 1000 for c in chunks)
    sections = {c.heading_path[-1].split()[0] for c in chunks if c.heading_path}
    for n in range(1, 16):
        assert f"RHP-{n}" in sections


def test_i12_hazards_triage_paths_name_the_hazard():
    chunks = chunk_markdown(extract(_real("govuk/awaabs-law-phase-2-hazards-triage.pdf").read_bytes()).markdown)
    definitions = [c.heading_path for c in chunks if c.heading_path and c.heading_path[-1].endswith("Definition")]
    tops = {p[0] for p in definitions}
    assert {"Damp and mould", "Excess cold"} <= tops


@pytest.mark.parametrize("name", ["awaabs-law-phase-1-guidance.pdf", "awaabs-law-phase-2-guidance.pdf"])
def test_i12_guidance_pdfs_mostly_have_heading_paths(name):
    chunks = chunk_markdown(extract(_real(f"govuk/{name}").read_bytes()).markdown)
    assert all(len(c.text) <= 1000 for c in chunks)
    with_path = [c for c in chunks if c.heading_path]
    assert len(with_path) >= 0.9 * len(chunks)
    tops = [p.heading_path[0] for p in with_path]
    assert any(re.match(r"1\.? Introduction", t) for t in tops)
    assert all(c.page for c in chunks)


# --- AD: chunking review, 15 Dec (docs/test-plan.md section AD) -----------------------------------------

_SENTENCES = [f"Sentence number {i} says that the landlord must act within {i + 3} working days of the report."
              for i in range(60)]


def _section(sentences):
    return "## RHP-4 Long section\n\n" + " ".join(sentences)


def _ids(markdown):
    return [c.chunk_id for c in chunk_markdown(markdown)]


def test_ad1_same_length_edit_changes_at_most_two_chunks():
    base = _ids(_section(_SENTENCES))
    assert len(base) >= 6
    for old, new in (("number 2 ", "number two "), ("number 30 ", "number thirty "), ("number 59 ", "number fifty-nine ")):
        edited = _ids(_section([s.replace(old, new) for s in _SENTENCES]))
        assert len(edited) == len(base) and len(set(edited) - set(base)) <= 2


def test_ad2_insertion_at_the_end_keeps_every_earlier_chunk():
    base = _ids(_section(_SENTENCES))
    longer = _ids(_section(_SENTENCES + ["A last rule was added by the policy team."]))
    assert set(base[:-1]) <= set(longer)


def test_ad3_insertion_near_the_start_recuts_the_section():
    """A limit, not a goal: packing is greedy, so every later boundary moves."""
    base = _ids(_section(_SENTENCES))
    new = _ids(_section(_SENTENCES[:2] + ["An extra rule was added here by the policy team."] + _SENTENCES[2:]))
    assert len(set(new) - set(base)) >= len(base) - 1


def _table(rows: int) -> str:
    body = "\n".join(f"| P{i % 4 + 1} | Hazard type {i} with a fairly long description of the situation | {i + 1} working days |"
                     for i in range(rows))
    return "## Timescales\n\n| Priority | Description | Deadline |\n|---|---|---|\n" + body


def test_ad4_long_table_chunks_repeat_the_header_and_keep_whole_rows():
    chunks = chunk_markdown(_table(20))
    assert len(chunks) >= 2
    header = "| Priority | Description | Deadline |\n|---|---|---|"
    for c in chunks:
        assert c.text.startswith(header) and len(c.text) <= 1000
        assert all(l.startswith("|") and l.endswith("|") for l in c.text.splitlines())
    rows = [l for c in chunks for l in c.text.splitlines() if "Hazard type" in l]
    assert len(rows) == 20 and len(set(rows)) == 20


def test_ad5_short_table_is_one_chunk_and_unchanged():
    chunks = chunk_markdown(_table(3))
    assert len(chunks) == 1 and chunks[0].text.startswith("| Priority")
