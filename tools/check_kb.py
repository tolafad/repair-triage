"""Retrieval smoke test, run by infra/deploy-kb.ps1 after ingestion.

One question per document, each about something only that document says. A check
passes only if a passage from the expected document that CONTAINS the key phrase
is in the top results. (8 Nov: a source-only check passed while the right passage
was missing, so the phrase is required.) Run by hand with:
    $env:AWS_PROFILE = "personal"; uv run python tools/check_kb.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.kb import PolicySearch  # noqa: E402

# (question, expected source prefix, phrase that must appear in a retrieved passage)
CHECKS = [
    ("Who replaces light bulbs and fuses in tenants' own appliances?",
     "Riverside Homes repairs policy", "light bulbs"),
    ("How long does a landlord have to investigate a potential significant hazard after becoming aware of it?",
     "GOV.UK Awaab's Law", "10 working days"),
    ("Which hazards are added to Awaab's Law from 30 November 2026?",
     "GOV.UK Awaab's Law Phase 2", "excess cold"),
    ("Should landlords ask for medical evidence of a tenant's vulnerability when triaging a hazard?",
     "GOV.UK Awaab's Law", "medical evidence"),
]


def norm(text: str) -> str:
    return " ".join(text.lower().replace("’", "'").split())


def main():
    search = PolicySearch()
    failures = 0
    for question, source, phrase in CHECKS:
        passages = search.search(question)
        rank = next((i for i, p in enumerate(passages, 1)
                     if p.source.startswith(source) and norm(phrase) in norm(p.text)), None)
        failures += rank is None
        verdict = f"OK (rank {rank})" if rank else "FAIL"
        print(f"{verdict:12} {question}\n             needs '{phrase}' from {source}")
        for i, p in enumerate(passages, 1):
            page = f" p.{p.page}" if p.page else ""
            hit = "*" if i == rank else " "
            print(f"         {hit}{i}. {p.score:.3f} {p.source}{page}: {p.text[:80].replace(chr(10), ' ')}...")
    print(f"\n{len(CHECKS) - failures}/{len(CHECKS)} retrieval checks passed")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
