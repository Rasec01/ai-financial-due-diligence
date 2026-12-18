"""
QA evaluation.

1. Gold questions (generated from the annotated values, not from the extractor): the answer
   counts as correct within 0.5% relative (0.1 percentage points for percentages). Abstaining
   is scored separately from answering wrongly, because a wrong confident number is the
   failure that matters in due diligence.
2. FinanceBench questions on the same filings (Islam et al., 2023): retrieval evidence-page
   recall@k, and, for questions whose expert answer contains a number, whether the system's
   verified number appears in it.
"""
from __future__ import annotations

import re

from fdd.parsing.numbers import numbers_in_text
from fdd.qa.answer import ask, retrieve_pages
from fdd.verification.citations import verify_citation


def score_gold(analysis, questions) -> dict:
    res = {"n": 0, "correct": 0, "wrong": 0, "abstain": 0, "verified": 0, "citations_ok": 0, "evidence_page_ok": 0, "items": []}
    for q in questions:
        a = ask(q["question"], analysis, mode="structured")
        res["n"] += 1
        ok = None
        if a.method == "abstain" or a.value is None:
            res["abstain"] += 1
            status = "abstain"
        else:
            if q["unit"] == "pct":
                ok = abs(a.value - q["answer"]) <= 0.001
            else:
                ok = abs(a.value - q["answer"]) <= 0.005 * abs(q["answer"]) + 1e-9
            res["correct" if ok else "wrong"] += 1
            status = "correct" if ok else "wrong"
            res["verified"] += a.verified
            res["citations_ok"] += all(verify_citation(analysis.doc, c).ok for c in a.evidence)
            res["evidence_page_ok"] += {c.page for c in a.evidence} <= set(q["pages"])
        res["items"].append({"id": q["id"], "status": status, "expected": q["answer"], "got": a.value, "answer": a.answer})
    return res


def score_financebench(analysis, index, items, k: int = 5) -> dict:
    res = {"n": 0, "page_hit": 0, "numeric": 0, "numeric_match": 0, "items": []}
    for it in items:
        res["n"] += 1
        pages = set(retrieve_pages(it["question"], analysis, index, k=k))
        hit = bool(pages & set(it["evidence_pages"]))
        res["page_hit"] += hit
        a = ask(it["question"], analysis, index, mode="auto")
        gold_nums = [n for n in numbers_in_text(it["answer"]) if not n["year"]]
        match = None
        if gold_nums and a.method == "structured" and a.value is not None:
            res["numeric"] += 1
            # units and sign conventions differ between answer keys: compare magnitudes in %, x, $m and $bn
            vals = [a.value] + [n["value"] if not n["percent"] else n["number"] / 100 for n in numbers_in_text(a.answer) if not n["year"]]
            cands = [abs(v) * f for v in vals for f in (1, 100, 1e-6, 1e-9)]
            match = any(abs(c - abs(g["number"])) <= max(0.015 * abs(g["number"]), 0.051) for c in cands for g in gold_nums)
            res["numeric_match"] += match
        res["items"].append({"id": it["financebench_id"], "question": it["question"], "gold": it["answer"][:200],
                             "page_hit": hit, "method": a.method, "answer": a.answer[:200], "numeric_match": match,
                             "verified": a.verified})
    return res
