"""
Hallucination detection for free-text answers (from an LLM, an analyst, or this system).

Each sentence of an answer is a claim. A claim is checked, without any model, by:

1. Citations: every citation must resolve to real text in the document (citations.py).
2. Numeric grounding: every number in the claim (years excluded) must appear in the cited
   text, allowing for scale words and rounding ("$34.2 billion" matches "34,229" on a page
   in millions), or be derivable from at most two cited numbers by one arithmetic step
   (ratio, difference, sum, growth rate).
3. Consistency with extracted statements: if the claim names a known concept and a year
   ("revenue in 2022 was ..."), its number must agree with the cited statement value.
4. Period check: a year in the claim must appear in the cited text or be a statement period.

Verdicts: supported, contradicted (conflicts with the statements), unsupported (a number
or citation that cannot be traced), unverifiable (no numbers and no valid citation).
"""
from __future__ import annotations

import itertools
import math
import re

from ..extraction.taxonomy import BY_NAME
from ..models import Citation, ClaimVerdict, Document, FinancialValue
from ..parsing.numbers import detect_scale, numbers_in_text
from .citations import verify_citation

SENT = re.compile(r"(?<=[.!?])\s+(?=[A-Z(])")
YEAR = re.compile(r"\b(?:FY\s?)?((?:19|20)\d{2})\b")

# words in a claim that name a canonical concept
CONCEPT_WORDS = {
    "revenue": r"\b(revenues?|net sales|sales to customers|total sales|net revenue)\b",
    "net_income": r"\b(net (income|earnings|loss|profit))\b",
    "operating_income": r"\b(operating (income|profit|loss)|loss from operations|income from operations)\b",
    "gross_profit": r"\bgross (profit|margin dollars)\b",
    "total_assets": r"\btotal assets\b",
    "cfo": r"\b(cash (flow )?(provided by|from|used in) operat\w+|operating cash flow)\b",
    "capex": r"\b(capital expenditures?|capex|purchases of property)\b",
    "cash": r"\bcash and cash equivalents\b",
    "long_term_debt": r"\blong-term debt\b",
    "total_equity": r"\btotal (shareholders'? |stockholders'? )?equity\b",
    "eps_diluted": r"\bdiluted (earnings|net income|loss) per (common )?share\b|\bdiluted eps\b",
    "eps_basic": r"\bbasic (earnings|net income|loss) per (common )?share\b|\bbasic eps\b",
    "total_liabilities": r"\btotal liabilities\b(?! and)",
}


def split_claims(text: str) -> list[str]:
    return [s.strip() for s in SENT.split(text.strip()) if s.strip()]


def _sig_tolerance(raw_number: float, scale: float) -> float:
    """Half a unit of the last stated digit: '34.2 billion' is accurate to +/-0.05 billion."""
    s = f"{raw_number}"
    decimals = len(s.split(".")[1].rstrip("0")) if "." in s else 0
    return 0.5 * 10 ** (-decimals) * scale


def _candidates(text: str, page_scale: float) -> list[float]:
    """Numbers in cited text, read both as printed and in the page's stated units."""
    vals = []
    for n in numbers_in_text(text):
        if n["year"]:
            continue
        v = n["value"]
        vals.append(v)
        if n["scale"] == 1.0 and not n["percent"] and page_scale != 1.0:
            vals.append(v * page_scale)
    return vals


def _matches(x: float, tol: float, pool: list[float]) -> float | None:
    for v in pool:
        if abs(abs(v) - abs(x)) <= max(tol, 1e-9 + 1e-6 * abs(x)):
            return v
    return None


DOWN = re.compile(r"\b(fell|fall|decreas\w*|declin\w*|drop\w*|lower|down|reduc\w*|contract\w*)\b", re.I)
UP = re.compile(r"\b(rose|rise|increas\w*|grew|grow\w*|higher|up|improv\w*|expand\w*)\b", re.I)


def _derivable(x: float, tol: float, pool: list[float], is_pct: bool, direction: int = 0):
    """x from one arithmetic step on two cited numbers; `direction` -1/+1 must match a change's sign."""
    pool = [v for v in dict.fromkeys(pool) if v != 0][:40]
    target = x / 100 if is_pct else x
    t_tol = tol / 100 if is_pct else tol
    for a, b in itertools.permutations(pool, 2):
        ops = {"a/b": a / b, "(a-b)/b": (a - b) / b, "a-b": a - b, "a+b": a + b}
        for name, val in ops.items():
            if abs(abs(val) - abs(target)) <= max(t_tol, 1e-9):
                if direction and name in ("(a-b)/b", "a-b") and val * direction < 0:
                    continue
                return name.replace("a", f"{a:,.4g}", 1).replace("b", f"{b:,.4g}")
    return None


def check_claim(doc: Document, claim: str, citations: list[Citation],
                facts: dict[tuple[str, str], FinancialValue] | None = None) -> ClaimVerdict:
    facts = facts or {}
    reasons, checked = [], []
    valid, texts, context = [], [], []
    for c in citations:
        chk = verify_citation(doc, c)
        if chk.ok:
            valid.append(c)
            page = doc.page(c.page)
            s, e = chk.found_at
            # numbers must come from the cited span itself (extended only to whole lines), never from
            # surrounding text: a wider window makes almost any percentage derivable by chance
            ls = page.text.rfind("\n", 0, s) + 1
            le = page.text.find("\n", e)
            le = len(page.text) if le < 0 else le
            texts.append((page.text[ls:le], detect_scale(" ".join(ln.text for ln in page.lines[:12]))))
            context.append(page.text[max(0, s - 400):e + 200])     # for the period check only
        else:
            reasons.append(f"invalid citation (page {c.page}): {'; '.join(chk.reasons)}")
    pool = [v for t, sc in texts for v in _candidates(t, sc)]
    cited_text = " ".join(t for t, _ in texts) + " " + " ".join(context)
    nums = [n for n in numbers_in_text(claim) if not n["year"]]
    direction = -1 if DOWN.search(claim) else 1 if UP.search(claim) else 0
    status = "supported"
    for n in nums:
        tol = _sig_tolerance(n["number"], n["scale"] if not n["percent"] else 1.0)
        rec = {"text": n["raw"], "value": n["value"], "percent": n["percent"]}
        hit = None if n["percent"] else _matches(n["value"], tol, pool)
        if hit is None and n["percent"]:
            hit = _matches(n["number"], 0.5 * 10 ** -_decimals(n["raw"]), [v for t, _ in texts for v in
                                                                           [m["number"] for m in numbers_in_text(t) if m["percent"]]])
        if hit is not None:
            rec["grounded"] = "verbatim"
        else:
            how = _derivable(n["value"] if not n["percent"] else n["number"], tol if not n["percent"] else
                             0.5 * 10 ** -_decimals(n["raw"]), pool, n["percent"], direction)
            if how:
                rec["grounded"] = f"derived: {how}"
            else:
                rec["grounded"] = None
                reasons.append(f"number {n['raw']} is not in the cited text and cannot be derived from it")
                status = "unsupported"
        checked.append(rec)
    # consistency with the extracted statements
    years = YEAR.findall(claim)
    for concept, pat in CONCEPT_WORDS.items():
        if not re.search(pat, claim, re.I):
            continue
        for y in years:
            fact = facts.get((concept, y))
            if not fact:
                continue
            money = [n for n in nums if not n["percent"] and (n["currency"] or n["scale"] > 1)]
            if money and all(abs(abs(m["value"]) - abs(fact.value)) > max(_sig_tolerance(m["number"], m["scale"]),
                                                                          0.005 * abs(fact.value)) for m in money):
                reasons.append(f"{BY_NAME[concept].name} {y} in the statements is {fact.value:,.0f} "
                               f"({fact.label}, page {fact.citation.page})")
                status = "contradicted"
    # period check
    for y in years:
        if valid and y not in cited_text and not any(f.period == y for f in facts.values()):
            reasons.append(f"year {y} does not appear in the cited text")
            if status == "supported":
                status = "unsupported"
    if not valid and citations:
        status = "unsupported" if status == "supported" else status
    if not citations and not nums:
        status = "unverifiable"
    elif not citations and nums and status == "supported":
        status = "unsupported"
        reasons.append("numbers given without any citation")
    return ClaimVerdict(claim=claim, status=status, numbers_checked=checked, reasons=reasons)


def _decimals(raw: str) -> int:
    m = re.search(r"\d+\.(\d+)", raw)
    return len(m.group(1)) if m else 0


def verify_answer(doc: Document, answer: str, citations: list[Citation],
                  facts: dict | None = None, per_claim: dict[int, list[Citation]] | None = None) -> list[ClaimVerdict]:
    """Check every sentence of an answer. `per_claim` maps a sentence index to its own citations."""
    out = []
    for i, claim in enumerate(split_claims(answer)):
        out.append(check_claim(doc, claim, (per_claim or {}).get(i, citations), facts))
    return out


def is_hallucination(verdicts: list[ClaimVerdict]) -> bool:
    return any(v.status in ("unsupported", "contradicted") for v in verdicts)
