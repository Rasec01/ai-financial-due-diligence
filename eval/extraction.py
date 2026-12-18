"""
Field-level evaluation of statement extraction against the gold annotations.

A gold value is matched by (concept, period). An extracted value is:
- correct: equal to the gold value as printed (|diff| < half a unit of the stated scale)
- wrong value: matched (concept, period) but a different number (usually the wrong row)
- missed: in gold, not extracted
- spurious: extracted for a concept/period the gold set says is not presented on one line

Citation checks: the cited page equals the gold page, and the cited span, re-read from the
document, parses back to the extracted number (verification.citations).
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field

import yaml

from fdd.extraction.taxonomy import BY_NAME, INTERNAL
from fdd.models import Document, FinancialValue
from fdd.verification.citations import verify_value_citation

GOLD_CONCEPTS = set(BY_NAME) - INTERNAL


@dataclass
class ExtractionScore:
    doc_id: str
    correct: int = 0
    wrong: int = 0
    missed: int = 0
    spurious: int = 0
    page_ok: int = 0
    citation_ok: int = 0
    errors: list[dict] = field(default_factory=list)
    by_concept: dict = field(default_factory=lambda: defaultdict(lambda: [0, 0]))   # concept -> [correct, gold]

    @property
    def gold(self):
        return self.correct + self.wrong + self.missed

    @property
    def extracted(self):
        return self.correct + self.wrong + self.spurious

    @property
    def precision(self):
        return self.correct / self.extracted if self.extracted else 0.0

    @property
    def recall(self):
        return self.correct / self.gold if self.gold else 0.0

    @property
    def f1(self):
        p, r = self.precision, self.recall
        return 2 * p * r / (p + r) if p + r else 0.0


def load_gold(path) -> dict:
    return yaml.safe_load(open(path, encoding="utf-8"))


def score(doc: Document, values: list[FinancialValue], gold: dict) -> ExtractionScore:
    s = ExtractionScore(doc_id=gold["doc_id"])
    g = {(v["concept"], v["period"]): v for v in gold["values"]}
    periods = {v["period"] for v in gold["values"]}
    ex = {}
    for v in values:
        if v.concept in GOLD_CONCEPTS and v.period in periods:
            ex.setdefault((v.concept, v.period), v)
    for key, gv in g.items():
        s.by_concept[key[0]][1] += 1
        e = ex.get(key)
        gold_units = gv["reported"] * gv["scale"]
        if e is None:
            s.missed += 1
            s.errors.append({"type": "missed", "concept": key[0], "period": key[1], "gold": gv["reported"]})
            continue
        if abs(e.value - gold_units) < 0.5 * gv["scale"] * (0.01 if gv["scale"] == 1 else 1):
            s.correct += 1
            s.by_concept[key[0]][0] += 1
            s.page_ok += e.citation.page == gv["page"]
            s.citation_ok += verify_value_citation(doc, e).ok
        else:
            s.wrong += 1
            s.errors.append({"type": "wrong", "concept": key[0], "period": key[1], "gold": gv["reported"],
                             "extracted": e.value / gv["scale"], "label": e.label, "page": e.citation.page})
    for key, e in ex.items():
        if key not in g:
            s.spurious += 1
            s.errors.append({"type": "spurious", "concept": key[0], "period": key[1],
                             "extracted": e.reported, "label": e.label})
    return s
