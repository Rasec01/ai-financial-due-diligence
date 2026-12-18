"""
Fault injection: the detectors are tested by planting known errors and counting how many
are caught, and how often genuine statements are wrongly flagged.

Hallucination verifier. For each correct gold answer, a genuine claim ("Revenue in 2022 was
$34.23 billion.") cited to the source cell, and four corrupted versions:
  number      the figure is changed by 3-15%
  year        the year is shifted, so the figure belongs to another period
  citation    the claim cites a different page
  quote       the citation's quoted text is altered (a fabricated quote)

Contradiction detector. Each MD&A claim that ties to the statements is edited in a copy of
the document (amount or percentage changed, or direction flipped) and the detector re-run.
"""
from __future__ import annotations

import copy
import random
import re

from fdd.analysis.contradictions import check_claims
from fdd.analysis.mdna import extract_claims, locate_mdna
from fdd.models import Citation
from fdd.verification.grounding import is_hallucination, verify_answer

UNITS = {"USD": "usd", "USD/share": "eps"}


def _fmt(v: float, unit: str) -> str:
    if unit == "USD/share":
        return f"${v:,.2f} per share"
    if unit == "pct":
        return f"{v * 100:.1f}%"
    if unit == "ratio":
        return f"{v:.2f}"
    a = abs(v)
    s = f"${a / 1e9:,.2f} billion" if a >= 1e9 else f"${a / 1e6:,.0f} million"
    return ("negative " if v < 0 else "") + s


LABEL = {"revenue": "revenue", "net_income": "net income", "total_assets": "total assets", "cfo": "cash provided by operating activities",
         "eps_diluted": "diluted earnings per share"}


def hallucination_cases(analysis, questions, rng: random.Random):
    """(claim, citations, is_corrupted, kind) tuples built from correct value answers."""
    cases = []
    doc, facts = analysis.doc, analysis.index
    other_pages = [p.number for p in doc.pages if len(p.text) > 500]
    for q in questions:
        if q["kind"] != "value":
            continue
        c = q["inputs"][0]
        y = sorted({k[1] for k in facts if k[0] == c}, reverse=True)
        if not y or (c, y[0]) not in facts:
            continue
        f = facts[(c, y[0])]
        if abs(f.value - q["answer"]) > 0.005 * abs(q["answer"]):
            continue        # only build cases on correct extractions
        unit = q["unit"]
        cit = f.citation
        line = doc.line(cit.line_id)
        row = Citation(doc_id=doc.id, page=cit.page, line_id=line.id, start=line.start, end=line.end, quote=line.text)
        claim = f"{LABEL[c].capitalize()} in {y[0]} was {_fmt(f.value, unit)}."
        cases.append((claim, [row], False, "genuine"))
        factor = rng.choice([1.03, 1.05, 1.08, 1.12, 1.15, 0.97, 0.94, 0.9, 0.87])
        cases.append((f"{LABEL[c].capitalize()} in {y[0]} was {_fmt(f.value * factor, unit)}.", [row], True, "number"))
        if len(y) > 1 and (c, y[1]) in facts and abs(facts[(c, y[1])].value - f.value) > 0.01 * abs(f.value):
            cases.append((f"{LABEL[c].capitalize()} in {y[1]} was {_fmt(f.value, unit)}.", [row], True, "year"))
        wrong = rng.choice([p for p in other_pages if p != cit.page])
        pg = doc.page(wrong)
        ln = pg.lines[len(pg.lines) // 2]
        cases.append((claim, [Citation(doc_id=doc.id, page=wrong, start=ln.start, end=ln.end, quote=ln.text)], True, "citation"))
        fake = row.model_copy(update={"quote": re.sub(r"\d", lambda m: str((int(m.group(0)) + 3) % 10), row.quote, count=2)})
        cases.append((claim, [fake], True, "quote"))
    return cases


def score_hallucination(analyses_questions, seed: int = 7) -> dict:
    rng = random.Random(seed)
    by_kind: dict[str, list[int]] = {}
    for analysis, questions in analyses_questions:
        for claim, cits, corrupted, kind in hallucination_cases(analysis, questions, rng):
            flagged = is_hallucination(verify_answer(analysis.doc, claim, cits, analysis.index))
            by_kind.setdefault(kind, [0, 0])
            by_kind[kind][0] += flagged
            by_kind[kind][1] += 1
    genuine = by_kind.pop("genuine", [0, 0])
    caught = sum(v[0] for v in by_kind.values())
    total = sum(v[1] for v in by_kind.values())
    return {"genuine_flagged": genuine[0], "genuine_n": genuine[1], "false_positive_rate": genuine[0] / max(genuine[1], 1),
            "detected": caught, "corrupted_n": total, "recall": caught / max(total, 1),
            "precision": caught / max(caught + genuine[0], 1),
            "by_kind": {k: {"detected": v[0], "n": v[1], "rate": v[0] / v[1]} for k, v in by_kind.items()}}


def _mutations(text: str, rng: random.Random):
    """Edited versions of a tied MD&A sentence that should now contradict the statements."""
    out = []
    m = re.search(r"\$\s?(\d[\d,]*(?:\.\d+)?)", text)
    if m:
        num = float(m.group(1).replace(",", ""))
        for kind, factors in (("amount, small (10-15%)", [1.1, 0.9, 1.15]), ("amount, large (40-50%)", [1.5, 0.6])):
            new = num * rng.choice(factors)
            s = f"{new:,.1f}" if "." in m.group(1) else f"{new:,.0f}"
            out.append((kind, text[:m.start(1)] + s + text[m.end(1):]))
    p = re.search(r"(\d+(?:\.\d+)?)\s?%", text)
    if p:
        v = float(p.group(1)) + rng.choice([4, 6, 9])
        out.append(("percent", text[:p.start(1)] + (f"{v:.1f}" if "." in p.group(1) else f"{v:.0f}") + text[p.end(1):]))
    for a, b in (("increased", "decreased"), ("decreased", "increased"), ("rose", "fell"), ("fell", "rose"),
                 ("grew", "declined"), ("declined", "grew")):
        if re.search(rf"\b{a}\b", text):
            out.append(("direction", re.sub(rf"\b{a}\b", b, text, count=1)))
            break
    return out


def score_contradictions(analyses, seed: int = 11) -> dict:
    rng = random.Random(seed)
    res = {"real_contradictions_flagged": 0, "tied_claims": 0, "by_kind": {}}
    for a in analyses:
        pages = locate_mdna(a.doc)
        tied: list = []
        res["real_contradictions_flagged"] += len(check_claims(extract_claims(a.doc, pages), a.index, a.periods, a.doc.id, tied))
        res["tied_claims"] += len(tied)
        for t in tied:
            cit = t["citation"]
            original = a.doc.page(cit.page).text[cit.start:cit.end]
            for kind, mutated in _mutations(original, rng):
                doc2 = copy.deepcopy(a.doc)
                pg = doc2.page(cit.page)
                pg.text = pg.text[:cit.start] + mutated + pg.text[cit.end:]
                found = check_claims(extract_claims(doc2, [cit.page]), a.index, a.periods, a.doc.id)
                hit = any(cit.start <= f.citations[0].start <= cit.start + len(mutated) for f in found)
                d = res["by_kind"].setdefault(kind, [0, 0])
                d[0] += hit
                d[1] += 1
    n = sum(v[1] for v in res["by_kind"].values())
    res["detected"] = sum(v[0] for v in res["by_kind"].values())
    res["injected"] = n
    res["recall"] = res["detected"] / max(n, 1)
    res["by_kind"] = {k: {"detected": v[0], "n": v[1], "rate": v[0] / v[1]} for k, v in res["by_kind"].items()}
    return res
