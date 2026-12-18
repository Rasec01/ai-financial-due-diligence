"""
Management's discussion and analysis (MD&A): locate the section, measure its tone, and
pull out the quantitative claims management makes about company-level results, so they
can be checked against the statements (contradictions.py).

Tone uses a small finance-specific word list in the style of Loughran and McDonald (2011).
The full LM Master Dictionary can be used instead by pointing FDD_LM_DICTIONARY at its CSV.
"""
from __future__ import annotations

import csv
import os
import re
from collections import Counter
from dataclasses import dataclass, field

from ..models import Citation, Document, Finding
from ..parsing.numbers import WORD_SCALE
from .text import Sentence, sentences

LEXICON = {
    "negative": """loss losses decline declined declines decrease decreased adverse adversely impairment impaired
        unfavorable weak weaker weakness challenging challenges headwinds lower deterioration deteriorated
        litigation charges charge restructuring disruption disruptions shortage shortages delays delayed
        volatility inflationary pressure pressures downturn closure closures failure failed penalty penalties""".split(),
    "positive": """growth grew increase increased improved improvement improvements strong stronger strength record
        favorable gains gain benefit benefited benefits higher exceeded robust momentum efficiencies success
        successful achieved expansion""".split(),
    "uncertainty": """may might could uncertain uncertainty uncertainties approximately assume assumptions believe
        anticipate anticipated expect expected estimate estimates estimated depend depends depending possible
        possibly risk risks unknown unpredictable variability fluctuations contingent""".split(),
    "litigious": """litigation lawsuit lawsuits plaintiff plaintiffs defendant settlement settlements claims court
        courts legal proceedings regulatory investigation investigations subpoena allegations alleged""".split(),
}
FLS = re.compile(r"\b(will|expects?|anticipates?|projects?|forecasts?|intends?|plans?|outlook|guidance|going forward)\b", re.I)
DRIVER = re.compile(r"\b(due to|driven by|primarily (as a result of|reflecting|due to|related to)|"
                    r"(primarily|mainly|largely|was|were|is|are) attributable to|"
                    r"reflect(s|ed|ing)? (higher|lower|the)|as a result of|partially offset by)\b", re.I)


def is_prose(text: str) -> bool:
    """A sentence of running text, not a table row, a table header or a table-of-contents line."""
    t = text.strip()
    words = re.findall(r"[A-Za-z][A-Za-z'’-]*", t)
    lower = [w for w in words if w[0].islower()]
    numbers = re.findall(r"\(?\$?\d[\d,.]*\)?%?", t)
    return (len(words) >= 8 and len(lower) >= 5 and len(numbers) <= max(2, len(words) // 4)
            and not re.search(r"(\d|\)|%|—|-)\s*$", t)
            and not re.match(r"^(note|item|table of contents)\b", t, re.I)
            and not re.search(r"\(dollars in|\$\s+\d[\d,.]*\s+(\(\d\)|\$|\d)|(\(?\d[\d,.]*\)?%?\s+){3}", t, re.I))


CHANGE = re.compile(r"\b(increased?|decreased?|grew|growth|declined?|rose|fell|higher|lower|improved|reduced|"
                    r"offset|favorabl[ey]|unfavorabl[ey]|impact(ed)?|charges?|gains?)\b", re.I)
HYPOTHETICAL = re.compile(r"\b(would|assuming|hypothetical|if (interest )?rates?|sensitivity)\b", re.I)


def is_driver(text: str) -> bool:
    """A stated reason for a change in results: prose about a change that has happened, not a sensitivity,
    a forward-looking statement or a statement of strategy."""
    return bool(DRIVER.search(text) and re.search(r"\d", text) and is_prose(text)
                and CHANGE.search(text) and not HYPOTHETICAL.search(text) and not FLS.search(text)
                and not re.search(r"\bstrateg(y|ic)\b", text, re.I))


def load_lexicon() -> dict[str, set[str]]:
    path = os.environ.get("FDD_LM_DICTIONARY")
    if path and os.path.exists(path):
        cats = {"negative": "Negative", "positive": "Positive", "uncertainty": "Uncertainty", "litigious": "Litigious"}
        out = {k: set() for k in cats}
        with open(path, newline="") as f:
            for row in csv.DictReader(f):
                for k, col in cats.items():
                    if row.get(col, "0") not in ("0", ""):
                        out[k].add(row["Word"].lower())
        return out
    return {k: set(v) for k, v in LEXICON.items()}


def locate_mdna(doc: Document) -> list[int]:
    """Pages from the 'Item 7. Management's Discussion' heading to the 'Item 7A' or 'Item 8' heading.

    The end heading often sits mid-page, so every line is searched, not only the top of the page. The
    first financial statement page is a hard stop in case the end heading is missed."""
    start_pat = re.compile(r"^item\s*7\.?\s*[-–—:.]?\s*management['’]?s\s+discussion", re.I)
    end_pat = re.compile(r"^item\s*(7a|8)\b(?!\s+of\b)", re.I)
    is_toc = lambda p: sum(1 for ln in p.lines if re.match(r"^item\s*\d", ln.text, re.I)) >= 4  # noqa: E731
    start = None
    for p in doc.pages:
        if is_toc(p):                        # a table of contents lists many items
            continue
        if any(start_pat.match(ln.text.strip()) for ln in p.lines[:12]):
            start = p.number
            break
    if start is None:
        return []
    from ..extraction.statements import find_statement_pages
    stmt_pages = [pg for pages in find_statement_pages(doc).values() for pg in pages if pg > start]
    hard_stop = min(stmt_pages) - 1 if stmt_pages else doc.pages[-1].number
    end = start
    for p in doc.pages[start - 1:]:
        if p.number > hard_stop:
            break
        lines = p.lines if p.number > start else p.lines[12:]
        if not is_toc(p) and any(end_pat.match(ln.text.strip()) for ln in lines):
            end = p.number if p.number > start else start
            break
        end = p.number
    return list(range(start, end + 1))


@dataclass
class MetricClaim:
    concept: str
    direction: int | None           # +1 increase, -1 decrease
    pct: float | None
    amount: float | None            # change amount, in units
    level: float | None             # resulting level ("to $34.2 billion"), in units
    qualified: bool                 # organic / constant currency / adjusted / segment language, or not at clause start
    sentence: Sentence
    years: list[str] = field(default_factory=list)   # years named in the sentence, latest first
    amount_tol: float = 0.0          # rounding of the stated amount ("$1.5 billion" is +/- $0.05 billion)
    raw: dict = field(default_factory=dict)


SUBJECTS = {
    "revenue": r"(total |consolidated |worldwide )?(net )?(sales|revenues?|revenue)",
    "net_income": r"net (income|earnings)( attributable to [a-z.&' ]+)?",
    "operating_income": r"operating (income|profit)|income from operations|earnings from operations",
    "gross_profit": r"gross (profit|margin)",
    "eps_diluted": r"diluted (earnings|net income) per (common )?share|diluted eps",
    "cfo": r"(net )?cash (provided by|from) operating activities|operating cash flows?",
}
VERB = r"(increased|decreased|rose|fell|grew|declined|was up|was down|were up|were down)"
CLAIM = re.compile(
    r"(?P<subject>\b(?:" + "|".join(f"(?:{v})" for v in SUBJECTS.values()) + r"))\s+(?:(?:for|in) (?:fiscal )?(?:20\d\d|the (?:year|quarter))\s+)?"
    r"(?:of \$[\d.,]+ (?:billion|million)\s+)?" + VERB +
    r"(?P<rest>(?:[^.;]|\.(?=\d)){0,200})", re.I)
# "Net revenue for 2022 was $23.6 billion, an increase of 44% compared to 2021"
CLAIM_LEVEL = re.compile(
    r"(?P<subject>\b(?:" + "|".join(f"(?:{v})" for v in SUBJECTS.values()) + r"))\s+(?:(?:for|in) (?:fiscal )?(?:(?:year )?20\d\d|the year)\s+)?"
    r"(?:was|were|totall?ed|of)\s+\$\s?(?P<level>\d[\d,]*(?:\.\d+)?)\s*(?P<scale>billion|million|thousand)?,?\s+"
    r"(?:representing\s+)?an?\s+(?P<dir>increase|decrease|decline|rise)\s+of\s+(?P<chg>\$?\s?\d[\d,]*(?:\.\d+)?\s?(?:%|percent|billion|million)?)",
    re.I)
AMOUNT = re.compile(r"\$\s?(\d[\d,]*(?:\.\d+)?)\s*(billion|million|thousand)?", re.I)
PCT = re.compile(r"(\d+(?:\.\d+)?)\s?(%|percent)", re.I)
# the subject must open its clause ("Net sales increased", "Total revenues ...", "In 2022, revenue ...");
# a capitalised word right before it ("BCA revenues", "FLNA net revenue") marks a segment
CLAUSE_START = re.compile(r"(^|[.:;•—–\-]\s*|,\s*|\b(total|consolidated|our|the company'?s|company|worldwide|overall)\s+|"
                          r"\bin (fiscal )?(year )?(19|20)\d{2},?\s+|\bfor (fiscal )?(year )?(19|20)\d{2},?\s+|^\s*)$", re.I)
QUALIFIERS = re.compile(r"organic|constant currency|excluding|adjusted|non-gaap|comparable|same[- ]store|"
                        r"segment|division|region|international|domestic|north america|europe|asia|latin|"
                        r"on a (pro forma|like-for-like)|quarter", re.I)


SEGMENT_HEAD = re.compile(r"\bsegments?\b|\bdivisions?\b|\bbusiness units?\b|\breportable\b|\bfranchise\b", re.I)


def _heading_context(doc: Document, s: Sentence, max_back: int = 1500) -> str:
    """The nearest heading-like lines above a sentence (short lines without terminal punctuation)."""
    text = doc.page(s.page).text[max(0, s.start - max_back):s.start]
    heads = [ln.strip() for ln in text.split("\n")
             if 3 < len(ln.strip()) < 60 and not re.search(r"[.,;]\s*$", ln) and not re.search(r"\d{2,}", ln)
             and ln.strip()[:1].isupper()]
    return " | ".join(heads[-2:])


def _concept(subject: str) -> str | None:
    for c, pat in SUBJECTS.items():
        if re.fullmatch(pat, subject.strip(), re.I):
            return c
    return None


def extract_claims(doc: Document, pages: list[int]) -> list[MetricClaim]:
    out = []
    for s in sentences(doc, pages):
        flat = s.flat
        if len(re.findall(r"\d[\d,.]*", flat)) > 10:      # a table read as a sentence
            continue
        for m in CLAIM.finditer(flat):
            concept = _concept(m.group("subject"))
            if not concept:
                continue
            verb = re.search(VERB, m.group(0), re.I).group(0).lower()
            direction = 1 if any(w in verb for w in ("increased", "rose", "grew", "up")) else -1
            rest = m.group("rest")
            pct = PCT.search(rest)
            amts = [(float(a.group(1).replace(",", "")) * WORD_SCALE.get((a.group(2) or "").lower(), 1.0), a) for a in AMOUNT.finditer(rest)]
            level = None
            amount = None
            amount_tol = 0.0
            for val, a in amts:
                before = rest[max(0, a.start() - 16):a.start()].lower()
                if re.search(r"\bto( a)?( (loss|income|profit|earnings) of)?\s*$", before):
                    level = -val if "loss" in before else val
                elif amount is None and re.search(r"(\bby|^|,|\bof)\s*$", before.strip() + " ") is not None:
                    amount = val
                    dec = len(a.group(1).split(".")[1]) if "." in a.group(1) else 0
                    amount_tol = 0.5 * 10 ** -dec * WORD_SCALE.get((a.group(2) or "").lower(), 1.0)
            pre = flat[:m.start()]
            after = flat[m.end("subject"):m.end("subject") + 30].lower()
            qualified = (bool(QUALIFIERS.search(pre[-80:] + " " + m.group(0))) or not CLAUSE_START.search(pre)
                         or after.lstrip().startswith(("as a percent", "margin", "per ")))
            if not qualified and SEGMENT_HEAD.search(_heading_context(doc, s)):
                qualified = True
            years = sorted(set(re.findall(r"\b(?:fiscal (?:year )?)?((?:19|20)\d{2})\b", flat)), reverse=True)
            out.append(MetricClaim(concept, direction, float(pct.group(1)) / 100 if pct else None, amount, level,
                                   qualified, s, years, amount_tol, {"match": m.group(0)}))
        for m in CLAIM_LEVEL.finditer(flat):
            concept = _concept(m.group("subject"))
            if not concept:
                continue
            scale = WORD_SCALE.get((m.group("scale") or "").lower(), 1.0)
            level = float(m.group("level").replace(",", "")) * scale
            direction = 1 if m.group("dir").lower() in ("increase", "rise") else -1
            chg = m.group("chg")
            pct = PCT.search(chg)
            amount, amount_tol = None, 0.0
            a = AMOUNT.search(chg)
            if a and not pct:
                amount = float(a.group(1).replace(",", "")) * WORD_SCALE.get((a.group(2) or "").lower(), scale)
            pre = flat[:m.start()]
            qualified = bool(QUALIFIERS.search(pre[-80:] + " " + m.group(0))) or not CLAUSE_START.search(pre)
            if not qualified and SEGMENT_HEAD.search(_heading_context(doc, s)):
                qualified = True
            years = sorted(set(re.findall(r"\b(?:fiscal (?:year )?)?((?:19|20)\d{2})\b", flat)), reverse=True)
            out.append(MetricClaim(concept, direction, float(pct.group(1)) / 100 if pct else None, amount, level,
                                   qualified, s, years, amount_tol, {"match": m.group(0)}))
    return out


def tone(doc: Document, pages: list[int]) -> dict:
    lex = load_lexicon()
    words = [w.lower() for p in pages for w in re.findall(r"[A-Za-z]+", doc.page(p).text)]
    n = max(len(words), 1)
    c = Counter(words)
    out = {k: sum(c[w] for w in v) / n for k, v in lex.items()}
    out["net_tone"] = (sum(c[w] for w in lex["positive"]) - sum(c[w] for w in lex["negative"])) / n
    out["words"] = n
    out["forward_looking_sentences"] = sum(1 for s in sentences(doc, pages) if FLS.search(s.flat))
    return out


def analyse_mdna(doc: Document) -> tuple[list[int], dict, list[MetricClaim], list[Finding]]:
    pages = locate_mdna(doc)
    if not pages:
        return [], {}, [], [Finding(kind="mdna", title="MD&A section not found", detail="No 'Item 7' heading was located.",
                                    severity="low", needs_review=True)]
    t = tone(doc, pages)
    claims = extract_claims(doc, pages)
    drivers = [s for s in sentences(doc, pages)
               if is_driver(s.flat)][:12]
    findings = [Finding(kind="mdna", title=f"MD&A tone: net {t['net_tone']:+.2%}, uncertainty {t['uncertainty']:.2%}",
                        detail=f"MD&A runs from page {pages[0]} to {pages[-1]} ({t['words']:,} words); "
                               f"{t['forward_looking_sentences']} forward-looking sentences.",
                        metrics={k: (round(v, 5) if isinstance(v, float) else v) for k, v in t.items()})]
    for s in drivers:
        findings.append(Finding(kind="mdna_driver", title="Stated driver of results", detail=s.flat[:400],
                                citations=[s.citation(doc.id)]))
    return pages, t, claims, findings
