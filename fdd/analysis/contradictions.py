"""
Contradictory disclosures: places where the filing disagrees with itself.

1. MD&A narrative vs statements: management says revenue "increased 5% to $34.2 billion";
   the statements say otherwise (direction, percentage or level).
2. Statement vs statement: net income opening the cash-flow statement differs from net
   income on the income statement; ending cash does not tie to the balance sheet.
3. Same figure, different values: a company-level metric stated in prose with an amount
   that disagrees with the statements.

Claims qualified as organic, constant-currency, adjusted or segment-level are skipped
(they legitimately differ). Every finding cites both sides and goes to human review.
"""
from __future__ import annotations

import re

from ..models import CheckStatus, Finding
from .mdna import MetricClaim

PCT_SLACK = 0.006           # 0.6 percentage points on top of the stated rounding
LEVEL_SLACK = 0.006         # 0.6% of the statement figure


def _stated_tol(pct: float) -> float:
    s = f"{pct * 100:g}"
    dec = len(s.split(".")[1]) if "." in s else 0
    return 0.5 * 10 ** -dec / 100


SCOPE_BAND = 0.25          # a stated amount must be within 25% of the company figure to count as company-level


def _periods_for(c: MetricClaim, periods: list[str]) -> tuple[str, str] | None:
    ys = [y for y in c.years if y in periods]
    if len(ys) >= 2:
        return ys[0], ys[1]
    if len(ys) == 1:
        prior = [p for p in periods if p < ys[0]]
        return (ys[0], max(prior)) if prior else None
    return (periods[0], periods[1]) if len(periods) >= 2 else None


def _company_scale(c: MetricClaim, cur: float, prev: float) -> bool:
    """Is the claim about the company total? A segment's numbers are a fraction of the total."""
    change = abs(cur - prev)
    if c.level is not None:        # a stated level is the strongest scope signal
        return abs(abs(c.level) - abs(cur)) <= SCOPE_BAND * abs(cur) or abs(abs(c.level) - abs(prev)) <= SCOPE_BAND * abs(prev)
    if re.search(r"\b(consolidated|total company|company-wide|worldwide)\b", c.sentence.flat, re.I):
        return True
    if c.pct is not None and prev and abs(abs(change / prev) - c.pct) <= _stated_tol(c.pct) + PCT_SLACK:
        return True       # the percentage ties out, so any mismatch in the amount is a genuine inconsistency
    if c.level is not None:
        return abs(abs(c.level) - abs(cur)) <= SCOPE_BAND * abs(cur) or abs(abs(c.level) - abs(prev)) <= SCOPE_BAND * abs(prev)
    if c.amount is not None:
        return change > 0 and abs(c.amount - change) <= SCOPE_BAND * change
    return False      # a bare percentage cannot be scoped


def check_claims(claims: list[MetricClaim], facts: dict, periods: list[str], doc_id: str,
                 verified: list | None = None) -> list[Finding]:
    """Contradiction findings; claims that tie out are appended to `verified` (if given)."""
    out = []
    for c in claims:
        if c.qualified:
            continue
        pp = _periods_for(c, periods)
        if not pp:
            continue
        t, p = pp
        cur, prev = facts.get((c.concept, t)), facts.get((c.concept, p))
        if not cur or not prev or not prev.value:
            continue
        if not _company_scale(c, cur.value, prev.value):
            continue
        actual_g = (cur.value - prev.value) / abs(prev.value)
        problems, metrics = [], {"stated_direction": c.direction, "actual_growth": round(actual_g, 4)}
        if c.direction and abs(actual_g) > 0.005 and (actual_g > 0) != (c.direction > 0):
            problems.append(f"says it {'rose' if c.direction > 0 else 'fell'}, statements show {actual_g:+.1%}")
        if c.pct is not None:
            metrics["stated_pct"] = c.pct
            if abs(abs(actual_g) - c.pct) > _stated_tol(c.pct) + PCT_SLACK:
                problems.append(f"states a {c.pct:.1%} change, statements show {abs(actual_g):.1%}")
        if c.level is not None:
            metrics["stated_level"] = c.level
            tol = max(0.5 * 10 ** (len(str(c.level)) - len(str(c.level).rstrip("0"))) , LEVEL_SLACK * abs(cur.value))
            if abs(c.level - abs(cur.value)) > max(tol, LEVEL_SLACK * abs(cur.value)) and \
                    abs(c.level - abs(prev.value)) > LEVEL_SLACK * abs(prev.value):
                problems.append(f"states a level of {c.level:,.0f}, statements show {cur.value:,.0f}")
        if c.amount is not None:
            diff = abs(cur.value - prev.value)
            metrics["stated_change"] = c.amount
            if abs(c.amount - diff) > c.amount_tol + 0.02 * diff + cur.scale:
                problems.append(f"states a change of {c.amount:,.0f}, statements show {diff:,.0f}")
        if not problems and verified is not None:
            verified.append({"claim": c.sentence.flat[:300], "concept": c.concept, "periods": [t, p],
                             "citation": c.sentence.citation(doc_id), "statement_citations": [cur.citation, prev.citation]})
        if problems:
            out.append(Finding(kind="contradiction", title=f"MD&A vs statements: {c.concept.replace('_', ' ')} ({t} vs {p})",
                               detail=f"\"{c.sentence.flat[:300]}\" — {'; '.join(problems)}.",
                               severity="high" if any("says it" in x for x in problems) else "medium",
                               metrics=metrics, citations=[c.sentence.citation(doc_id), cur.citation, prev.citation],
                               needs_review=True))
    return out


def _m(v: float) -> str:
    return f"{v / 1e6:,.0f} million" if abs(v) >= 1e6 else f"{v:,.0f}"


def check_statements(checks, facts, periods) -> list[Finding]:
    """Statement-vs-statement disagreements, from the identity checks."""
    out = []
    for chk in checks:
        if chk.status != CheckStatus.failed:
            continue
        out.append(Finding(kind="contradiction", title=f"Statements disagree: {chk.name} ({chk.period})",
                           detail=f"Expected {_m(chk.expected)}, found {_m(chk.actual)} (difference {_m(chk.difference)}). {chk.detail}",
                           severity="medium", citations=chk.citations, needs_review=True,
                           metrics={"difference": chk.difference}))
    for per in periods:
        is_ni = facts.get(("net_income_total", per)) or facts.get(("net_income", per))
        cf_ni = facts.get(("cf_net_income", per))
        if is_ni and cf_ni and abs(is_ni.value - cf_ni.value) > is_ni.scale and \
                not (facts.get(("net_income", per)) and abs(facts[("net_income", per)].value - cf_ni.value) <= is_ni.scale):
            out.append(Finding(kind="contradiction", title=f"Net income differs between income and cash-flow statements ({per})",
                               detail=f"Income statement {is_ni.value:,.0f} vs cash-flow statement {cf_ni.value:,.0f}.",
                               severity="medium", citations=[is_ni.citation, cf_ni.citation], needs_review=True))
    return out
