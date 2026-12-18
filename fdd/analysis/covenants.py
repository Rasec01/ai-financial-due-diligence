"""
Debt covenant extraction.

Finds financial maintenance covenants (leverage, interest coverage, debt-to-capital, ...)
in the filing's text, with the threshold, direction, facility and any compliance statement,
each cited to its sentence. Where the statements allow it, it also estimates the current
ratio and headroom, clearly labelled as an approximation: covenant definitions ("Adjusted
EBITDA", "Consolidated Net Debt") are set in the credit agreement, not in GAAP.
"""
from __future__ import annotations

import re

from ..models import Covenant, Document, Finding
from .text import Sentence, sentences

CUE = re.compile(r"covenant|require[sd]? (us|the company|the registrant|[a-z]+) to maintain|"
                 r"is required to (maintain|satisfy)|must maintain|financial ratio|limitation on", re.I)
METRICS = [
    ("interest_coverage", re.compile(r"interest coverage|ebitda to (total )?interest|ebitda-to-interest|"
                                     r"ratio of [^.]{0,60}ebitda[^.]{0,40} to [^.]{0,30}interest", re.I), "min"),
    ("fixed_charge_coverage", re.compile(r"fixed charge coverage", re.I), "min"),
    ("debt_to_cash_flow", re.compile(r"debt to (adjusted )?(operating )?cash flow", re.I), "max"),
    ("leverage_ratio", re.compile(r"leverage ratio|(net )?debt (to|divided by|/) (adjusted |consolidated )?ebitda", re.I), "max"),
    ("debt_to_capitalization", re.compile(r"debt (as a percentage of|to) (total )?capital(ization)?|debt[- ]to[- ]capital", re.I), "max"),
    ("secured_debt_limit", re.compile(r"(mortgage|secured) (debt|indebtedness)[^.]{0,80}(percentage|%|percent) of[^.]{0,40}tangible assets", re.I), "max"),
    ("net_worth", re.compile(r"(minimum |tangible )net worth", re.I), "min"),
]
MAX_W = re.compile(r"\bmaximum\b|not (be )?(higher|greater|more) than|not (to )?exceed|no (greater|higher|more) than|"
                   r"\blimitation on\b|\bat most\b|\bless than or equal", re.I)
MIN_W = re.compile(r"\bminimum\b|not (be )?less than|no less than|\bat least\b|greater than or equal", re.I)
THRESH = re.compile(r"(\d+(?:\.\d+)?)\s*(?:to\s*1(?:\.0+)?\b|x\b|times\b|%|percent\b)", re.I)
FACILITY = re.compile(r"(\$[\d.,]+ (?:billion|million)[^.]{0,40}?(?:credit (?:agreement|facility)|facility))|"
                      r"((?:revolving |five[- ]year |364-day )?credit (?:agreements?|facilit(?:y|ies))|bank debt facilities|"
                      r"five year facility agreement|revolving credit agreement|term loan(?: agreement)?|debt and credit facilities)", re.I)
INCURRENCE = re.compile(r"negative pledge|limit(s|ing)? (our|the company's) ability to|restrict", re.I)
COMPLY = re.compile(r"\bin compliance\b", re.I)
NONCOMPLY = re.compile(r"not in compliance|breach|event of default has occurred|failed to comply", re.I)
REPORTED = re.compile(r"(?:this ratio|the ratio)[^.]{0,40}?(?:was|of) (?:approximately )?(\d+(?:\.\d+)?)\s*(?:to 1|x|times)", re.I)


def _covenant_from(sent: Sentence, following: str, doc_id: str) -> list[Covenant]:
    s = sent.flat
    if not CUE.search(s):
        return []
    out = []
    for name, pat, default_dir in METRICS:
        m = pat.search(s)
        if not m:
            continue
        if name == "secured_debt_limit" and INCURRENCE.search(s) and "covenant" not in s.lower():
            continue
        window = s[max(0, m.start() - 160): m.end() + 160]
        direction = "max" if MAX_W.search(window) else "min" if MIN_W.search(window) else default_dir
        th = THRESH.search(s[m.start(): m.end() + 160]) or THRESH.search(window)
        threshold = float(th.group(1)) if th else None
        if threshold is not None and th.group(0).strip().endswith(("%", "percent")):
            threshold /= 100
        fac = FACILITY.search(s) or FACILITY.search(following)
        ctx = s + " " + following
        comp = False if NONCOMPLY.search(ctx) else True if COMPLY.search(ctx) else None
        explicit_dir = bool(MAX_W.search(window) or MIN_W.search(window))
        conf = 0.5 + 0.2 * (threshold is not None) + 0.15 * explicit_dir \
            + 0.15 * ("covenant" in s.lower() or "maintain" in s.lower())
        cov = Covenant(metric=name, direction=direction, threshold=threshold, threshold_text=th.group(0) if th else "",
                       facility=(fac.group(0) if fac else None), in_compliance_stated=comp, sentence=s,
                       citation=sent.citation(doc_id), confidence=round(min(conf, 1.0), 2))
        rep = REPORTED.search(following) or REPORTED.search(s)
        if rep:
            cov.threshold_text += f" (reported actual: {rep.group(1)})"
        out.append(cov)
    return out


def extract_covenants(doc: Document) -> list[Covenant]:
    sents = sentences(doc)
    found: dict[tuple, Covenant] = {}
    for i, sent in enumerate(sents):
        following = " ".join(x.flat for x in sents[i + 1:i + 3] if x.page == sent.page)
        preceding = " ".join(x.flat for x in sents[max(0, i - 2):i] if x.page == sent.page)
        for cov in _covenant_from(sent, following + " " + preceding, doc.id):
            key = (cov.metric, cov.direction)
            prev = found.get(key)
            if prev is None:
                found[key] = cov
            else:
                # keep the most informative mention; carry over a compliance statement
                if (cov.threshold is not None and prev.threshold is None) or cov.confidence > prev.confidence:
                    if prev.in_compliance_stated is not None and cov.in_compliance_stated is None:
                        cov.in_compliance_stated = prev.in_compliance_stated
                    found[key] = cov
                elif cov.in_compliance_stated is not None and prev.in_compliance_stated is None:
                    prev.in_compliance_stated = cov.in_compliance_stated
    return list(found.values())


def covenant_headroom(covs: list[Covenant], facts: dict, period: str) -> list[Finding]:
    """Approximate the covenant ratio from GAAP figures and report the headroom."""
    g = lambda c: facts.get((c, period))  # noqa: E731
    out = []
    for c in covs:
        if c.threshold is None:
            out.append(Finding(kind="covenant", title=f"{c.metric.replace('_', ' ')} covenant ({c.direction}) without a disclosed threshold",
                               detail="The filing names the covenant but not its level; request the credit agreement.",
                               severity="low", citations=[c.citation], needs_review=True))
            continue
        approx, formula = None, ""
        oi, da, ie = g("operating_income"), g("depreciation_amortization"), g("interest_expense")
        if c.metric == "interest_coverage" and oi and da and ie and ie.value:
            approx, formula = (oi.value + da.value) / ie.value, "(operating income + D&A) / interest expense"
        elif c.metric == "leverage_ratio" and oi and da and g("long_term_debt") and g("cash"):
            ebitda = oi.value + da.value
            if ebitda > 0:
                approx, formula = (g("long_term_debt").value - g("cash").value) / ebitda, "(long-term debt - cash) / (operating income + D&A)"
        detail = f"Threshold {c.direction} {c.threshold:g}."
        sev = "info"
        metrics = {"threshold": c.threshold, "direction": c.direction}
        if approx is not None:
            head = (c.threshold - approx) / c.threshold if c.direction == "max" else (approx - c.threshold) / c.threshold
            metrics.update({"approx_ratio": round(approx, 2), "headroom": round(head, 3), "formula": formula})
            detail += f" Approximate {period} ratio from GAAP figures: {approx:.2f} ({formula}); headroom {head:.0%}. " \
                      "Covenant definitions differ from GAAP, so treat this as an indication only."
            sev = "high" if head < 0 else "medium" if head < 0.15 else "info"
        out.append(Finding(kind="covenant", title=f"{c.metric.replace('_', ' ').capitalize()} covenant: {c.direction} {c.threshold:g}",
                           detail=detail, severity=sev, metrics=metrics, citations=[c.citation],
                           needs_review=sev in ("high", "medium")))
    return out
