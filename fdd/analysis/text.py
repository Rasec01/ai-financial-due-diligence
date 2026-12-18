"""Sentences with page offsets, so every sentence-level finding is a citation."""
from __future__ import annotations

import re
from dataclasses import dataclass

from ..models import Citation, Document

# a sentence ends at . ! ? followed by whitespace and an upper-case letter, digit or bullet;
# "3.9 times" or "U.S. dollars" do not end a sentence
BOUNDARY = re.compile(r"(?<![A-Z]\.[A-Z])(?<!\b[A-Z])(?<=[.!?;])\s+(?=[A-Z0-9•(\"“])")


@dataclass
class Sentence:
    page: int
    start: int
    end: int
    text: str

    @property
    def flat(self) -> str:
        return re.sub(r"\s+", " ", self.text)

    def citation(self, doc_id: str) -> Citation:
        return Citation(doc_id=doc_id, page=self.page, start=self.start, end=self.end, quote=self.text)


def _hard_breaks(t: str) -> list[int]:
    """
    Line ends that also end a sentence although there is no full stop: after a table row
    (the line ends in a number), after a short heading, or before a bullet.
    """
    out, pos = [], 0
    lines = t.split("\n")
    for i, ln in enumerate(lines[:-1]):
        pos += len(ln)
        nxt = lines[i + 1].lstrip()
        ends_num = bool(re.search(r"[\d%)]\s*$", ln)) and not re.search(r"\b(of|to|and|by|the|from|in|at)\s+\S*\d\S*\s*$", ln, re.I)
        heading = len(ln.strip()) < 60 and not re.search(r"[,;:]\s*$|\b(and|or|the|of|to|in|for|by|with|a|an)\s*$", ln, re.I)
        if nxt[:1] in "•●▪" or (nxt[:1].isupper() and (ends_num or heading) and not re.search(r"[.!?]\s*$", ln)):
            out.append(pos)
        pos += 1
    return out


def sentences(doc: Document, pages: list[int] | None = None, min_len: int = 25) -> list[Sentence]:
    out = []
    for p in doc.pages:
        if pages and p.number not in pages:
            continue
        t = p.text
        start = 0
        cuts = sorted([(m.start(), m.end()) for m in BOUNDARY.finditer(t)] + [(b, b + 1) for b in _hard_breaks(t)])
        for m in (type("M", (), {"start": lambda self, a=a: a, "end": lambda self, b=b: b})() for a, b in cuts):
            if m.start() < start:
                continue
            seg = t[start:m.start()]
            if len(seg.strip()) >= min_len:
                s = start + (len(seg) - len(seg.lstrip()))
                out.append(Sentence(p.number, s, m.start(), t[s:m.start()]))
            start = m.end()
        seg = t[start:]
        if len(seg.strip()) >= min_len:
            s = start + (len(seg) - len(seg.lstrip()))
            e = start + len(seg.rstrip())
            out.append(Sentence(p.number, s, e, t[s:e]))
    return out
