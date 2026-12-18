"""
Citation verification: does the cited text exist, where the citation says, and does it
actually contain what the claim says it contains?

These checks are deterministic and independent of whatever produced the citation (the
extractor, the retrieval layer or an LLM), so a citation that fails is caught whatever
its origin.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher

from ..models import Citation, Document, FinancialValue
from ..parsing.numbers import parse_cell


@dataclass
class CitationCheck:
    ok: bool
    reasons: list[str] = field(default_factory=list)
    found_at: tuple[int, int] | None = None     # (start, end) where the quote was actually found
    similarity: float = 0.0


def _norm(s: str) -> str:
    s = s.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"').replace("—", "-").replace("–", "-")
    return re.sub(r"\s+", " ", s).strip().lower()


def verify_citation(doc: Document, c: Citation) -> CitationCheck:
    """Exact check: the page exists and its text at [start:end] is the quote."""
    if c.doc_id != doc.id:
        return CitationCheck(False, [f"citation is for document {c.doc_id}, not {doc.id}"])
    if not 1 <= c.page <= len(doc.pages):
        return CitationCheck(False, [f"page {c.page} does not exist ({len(doc.pages)} pages)"])
    text = doc.page(c.page).text
    if 0 <= c.start < c.end <= len(text) and text[c.start:c.end] == c.quote:
        return CitationCheck(True, found_at=(c.start, c.end), similarity=1.0)
    # offsets wrong but the quote is on the page: still a valid citation, report the true position
    found = locate_quote(text, c.quote)
    if found and found[2] >= 0.97:
        # near-verbatim is fine for wording, never for figures: the numbers in the quote must be the source's
        if _digits(text[found[0]:found[1]]) != _digits(c.quote):
            return CitationCheck(False, ["quoted figures differ from the source text"], found_at=found[:2], similarity=found[2])
        return CitationCheck(True, ["offsets corrected"], found_at=found[:2], similarity=found[2])
    sim = found[2] if found else 0.0
    return CitationCheck(False, [f"quote not found on page {c.page} (best similarity {sim:.2f})"], similarity=sim)


def _digits(s: str) -> list[str]:
    return re.findall(r"\d[\d,.]*", s)


def locate_quote(page_text: str, quote: str) -> tuple[int, int, float] | None:
    """Find a quote in page text, tolerating whitespace, dash and quote-mark differences."""
    if not quote.strip():
        return None
    i = page_text.find(quote)
    if i >= 0:
        return i, i + len(quote), 1.0
    nt, nq = _norm(page_text), _norm(quote)
    j = nt.find(nq)
    if j >= 0:
        return _map_back(page_text, j, j + len(nq)) + (0.99,)
    # fuzzy: best window of the same length (quotes from a model are often slightly paraphrased)
    best = (0.0, 0)
    step = max(1, len(nq) // 4)
    for k in range(0, max(1, len(nt) - len(nq) + 1), step):
        r = SequenceMatcher(None, nq, nt[k:k + len(nq)], autojunk=False).ratio()
        if r > best[0]:
            best = (r, k)
    if best[0] < 0.6:
        return None
    k = best[1]
    for kk in range(max(0, k - step), min(len(nt) - len(nq), k + step) + 1):
        r = SequenceMatcher(None, nq, nt[kk:kk + len(nq)], autojunk=False).ratio()
        if r > best[0]:
            best = (r, kk)
    return _map_back(page_text, best[1], best[1] + len(nq)) + (best[0],)


def _map_back(text: str, ns: int, ne: int) -> tuple[int, int]:
    """Map offsets in the normalised text back to the original text (approximately)."""
    idx = [i for i, ch in enumerate(text) if not (ch.isspace() and i > 0 and text[i - 1].isspace())]
    idx = idx[len(text) - len(text.lstrip()):] if text[:1].isspace() else idx
    ns, ne = min(ns, len(idx) - 1), min(ne, len(idx))
    return idx[ns], (idx[ne - 1] + 1 if ne > 0 else 0)


def verify_value_citation(doc: Document, v: FinancialValue) -> CitationCheck:
    """The cited cell exists and parses back to the reported number."""
    chk = verify_citation(doc, v.citation)
    if not chk.ok:
        return chk
    parsed = parse_cell(v.citation.quote)
    if parsed is None or abs(parsed - v.reported) > 1e-9:
        return CitationCheck(False, [f"cited text '{v.citation.quote}' does not read as {v.reported}"], chk.found_at, chk.similarity)
    return chk
