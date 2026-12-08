"""Keyword search for the hybrid configuration (F14): BM25 in memory, then rank fusion.

Embeddings are weakest on exact terms ("RHP-8", "Section 11", "10 working days"), which
keyword search matches directly. The corpus is a few hundred chunks, so it is scored in
memory with the standard library: no search server and no new dependency.
"""
import math
import re
from collections import Counter

K1, B = 1.5, 0.75   # the usual BM25 defaults
RRF_K = 60          # reciprocal rank fusion constant, from the original paper
_WORD = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")   # "rhp-8" stays one word


def words(text: str) -> list[str]:
    return _WORD.findall(text.lower())


def rank(query: str, texts: list[str], top_k: int) -> list[int]:
    """Positions of the best texts for the query, best first. Texts sharing no word are left out."""
    docs = [Counter(words(t)) for t in texts]
    if not docs:
        return []
    lengths = [sum(d.values()) for d in docs]
    average = (sum(lengths) / len(docs)) or 1.0
    scores = [0.0] * len(docs)
    for term in set(words(query)):
        containing = sum(1 for d in docs if term in d)
        if not containing:
            continue
        idf = math.log(1 + (len(docs) - containing + 0.5) / (containing + 0.5))
        for i, d in enumerate(docs):
            tf = d[term]
            if tf:
                scores[i] += idf * tf * (K1 + 1) / (tf + K1 * (1 - B + B * lengths[i] / average))
    best = sorted((i for i in range(len(docs)) if scores[i] > 0), key=lambda i: (-scores[i], i))
    return best[:top_k]


def fuse(rankings: list[list[str]], top_k: int) -> list[str]:
    """Reciprocal rank fusion: a key scores 1/(60 + position) in each list it appears in."""
    total: dict[str, float] = {}
    for ranking in rankings:
        for position, key in enumerate(ranking, start=1):
            total[key] = total.get(key, 0.0) + 1.0 / (RRF_K + position)
    return sorted(total, key=lambda k: (-total[k], k))[:top_k]
