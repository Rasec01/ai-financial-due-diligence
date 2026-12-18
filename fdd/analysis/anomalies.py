"""
Accounting anomaly screens. Each is a well-known red flag, computed only from cited
statement values and reported with the inputs, so a reviewer can follow the arithmetic.
They are screens, not conclusions: a flag means "look here", and every flag goes to review.

- Beneish (1999) M-score, 8-variable version; above -1.78 suggests possible manipulation.
- Sloan (1996) accrual ratio: (net income - operating cash flow) / average total assets.
- Cash conversion: operating cash flow / net income.
- Receivables or inventory growing much faster than revenue.
- Gross-margin swings.
- Benford's law on the first digits of every number in the filing's tables (Nigrini MAD).
"""
from __future__ import annotations

import math
import re
from collections import Counter

from ..models import Document, Finding
from ..parsing.numbers import parse_cell


def _v(facts, c, p):
    f = facts.get((c, p))
    return f.value if f else None


def _cits(facts, pairs):
    """Citations of the inputs; a figure built from several printed lines cites each of them."""
    return [c for k in pairs if k in facts for c in (facts[k].components or [facts[k].citation])]


def _growth(a, b):
    return (a - b) / abs(b) if a is not None and b not in (None, 0) else None


def beneish(facts, t: str, p: str) -> Finding | None:
    g = lambda c, y: _v(facts, c, y)  # noqa: E731
    need = ["revenue", "receivables", "total_current_assets", "ppe_net", "total_assets", "depreciation_amortization",
            "sga", "net_income", "cfo"]
    if any(g(c, y) is None for c in need for y in (t, p)):
        return None
    cogs_t, cogs_p = g("cost_of_revenue", t), g("cost_of_revenue", p)
    gp_t = g("gross_profit", t) or (g("revenue", t) - cogs_t if cogs_t is not None else None)
    gp_p = g("gross_profit", p) or (g("revenue", p) - cogs_p if cogs_p is not None else None)
    if gp_t is None or gp_p is None:
        return None
    liab = lambda y: g("total_liabilities", y) or ((g("total_current_liabilities", y) or 0) + (g("long_term_debt", y) or 0))  # noqa: E731
    r = {
        "DSRI": (g("receivables", t) / g("revenue", t)) / (g("receivables", p) / g("revenue", p)),
        "GMI": (gp_p / g("revenue", p)) / (gp_t / g("revenue", t)),
        "AQI": (1 - (g("total_current_assets", t) + g("ppe_net", t)) / g("total_assets", t)) /
               max(1e-9, (1 - (g("total_current_assets", p) + g("ppe_net", p)) / g("total_assets", p))),
        "SGI": g("revenue", t) / g("revenue", p),
        "DEPI": (g("depreciation_amortization", p) / (g("depreciation_amortization", p) + g("ppe_net", p))) /
                (g("depreciation_amortization", t) / (g("depreciation_amortization", t) + g("ppe_net", t))),
        "SGAI": (g("sga", t) / g("revenue", t)) / (g("sga", p) / g("revenue", p)),
        "LVGI": (liab(t) / g("total_assets", t)) / (liab(p) / g("total_assets", p)),
        "TATA": (g("net_income", t) - g("cfo", t)) / g("total_assets", t),
    }
    m = (-4.84 + 0.92 * r["DSRI"] + 0.528 * r["GMI"] + 0.404 * r["AQI"] + 0.892 * r["SGI"] + 0.115 * r["DEPI"]
         - 0.172 * r["SGAI"] + 4.679 * r["TATA"] - 0.327 * r["LVGI"])
    flagged = m > -1.78
    drivers = [k for k, v in r.items() if (k == "TATA" and v > 0.05) or (k not in ("TATA", "SGAI", "LVGI") and v > 1.2)]
    return Finding(kind="anomaly", title=f"Beneish M-score {m:.2f} ({'above' if flagged else 'below'} the -1.78 threshold)",
                   detail=("Above -1.78 the model classifies a company as a possible earnings manipulator. "
                           f"Elevated components: {', '.join(drivers) or 'none'}. "
                           "AQI and DEPI are sensitive to acquisitions; read them with the acquisition notes.")
                   if flagged else "Below the -1.78 threshold.",
                   severity="medium" if flagged else "info", metrics={"m_score": round(m, 3), **{k: round(v, 3) for k, v in r.items()}},
                   citations=_cits(facts, [(c, y) for c in need for y in (t, p)]), needs_review=flagged)


def accruals(facts, t, p) -> Finding | None:
    ni, cfo, ta, tap = _v(facts, "net_income", t), _v(facts, "cfo", t), _v(facts, "total_assets", t), _v(facts, "total_assets", p)
    if None in (ni, cfo, ta):
        return None
    avg = (ta + tap) / 2 if tap else ta
    ratio = (ni - cfo) / avg
    flagged = ratio > 0.10
    return Finding(kind="anomaly", title=f"Sloan accrual ratio {ratio:.1%}",
                   detail=("Earnings are well ahead of operating cash flow; high accruals predict lower future earnings "
                           "(Sloan, 1996).") if flagged else "Accruals are within the normal range (below 10% of assets).",
                   severity="medium" if flagged else "info", metrics={"accrual_ratio": round(ratio, 4)},
                   citations=_cits(facts, [("net_income", t), ("cfo", t), ("total_assets", t), ("total_assets", p)]),
                   needs_review=flagged)


def cash_conversion(facts, t) -> Finding | None:
    ni, cfo = _v(facts, "net_income", t), _v(facts, "cfo", t)
    if None in (ni, cfo) or ni <= 0:
        return None
    r = cfo / ni
    flagged = r < 0.8
    return Finding(kind="anomaly", title=f"Cash conversion {r:.2f}x (operating cash flow / net income)",
                   detail="Less than 80% of reported earnings turned into operating cash." if flagged else "Earnings are backed by cash.",
                   severity="low" if flagged else "info", metrics={"cash_conversion": round(r, 3)},
                   citations=_cits(facts, [("net_income", t), ("cfo", t)]), needs_review=flagged)


def growth_gaps(facts, t, p) -> list[Finding]:
    out = []
    rev_g = _growth(_v(facts, "revenue", t), _v(facts, "revenue", p))
    for c, label in (("receivables", "Receivables"), ("inventories", "Inventories")):
        g = _growth(_v(facts, c, t), _v(facts, c, p))
        if rev_g is None or g is None:
            continue
        gap = g - rev_g
        flagged = gap > 0.10
        out.append(Finding(kind="anomaly", title=f"{label} grew {g:+.1%} against revenue {rev_g:+.1%}",
                           detail=(f"{label} grew {gap * 100:.0f} percentage points faster than revenue. " +
                                   ("This can signal aggressive revenue recognition or weaker collections"
                                    if c == "receivables" else "This can signal slow-moving or obsolete stock") +
                                   "; check for acquisitions in the year first.")
                           if flagged else "In line with revenue.",
                           severity="low" if flagged else "info", metrics={"growth": round(g, 4), "revenue_growth": round(rev_g, 4), "gap": round(gap, 4)},
                           citations=_cits(facts, [(c, t), (c, p), ("revenue", t), ("revenue", p)]), needs_review=flagged))
    return out


def margin_swing(facts, t, p) -> Finding | None:
    def gm(y):
        r, c = _v(facts, "revenue", y), _v(facts, "cost_of_revenue", y)
        return (r - c) / r if r and c is not None else None
    a, b = gm(t), gm(p)
    if a is None or b is None:
        return None
    d = a - b
    flagged = abs(d) > 0.03
    return Finding(kind="anomaly", title=f"Gross margin {a:.1%} vs {b:.1%} ({d * 100:+.1f} pp)",
                   detail="A margin move of more than 3 points deserves an explanation in MD&A." if flagged else "Stable.",
                   severity="low" if flagged else "info", metrics={"gross_margin": round(a, 4), "prior": round(b, 4)},
                   citations=_cits(facts, [("revenue", t), ("cost_of_revenue", t), ("revenue", p), ("cost_of_revenue", p)]),
                   needs_review=flagged)


BENFORD = [math.log10(1 + 1 / d) for d in range(1, 10)]


def benford(doc: Document, pages: list[int] | None = None) -> Finding | None:
    """First-digit test over numbers in table rows (lines with two or more numeric cells)."""
    digits = []
    for p in doc.pages:
        if pages and p.number not in pages:
            continue
        for ln in p.lines:
            vals = [parse_cell(t) for t in ln.text.split()]
            vals = [abs(v) for v in vals if v is not None and abs(v) >= 10]
            if len(vals) >= 2:
                for v in vals:
                    if 1900 <= v <= 2100 and float(v).is_integer():
                        continue
                    digits.append(int(str(int(v))[0]))
    n = len(digits)
    if n < 300:
        return None
    cnt = Counter(digits)
    obs = [cnt.get(d, 0) / n for d in range(1, 10)]
    mad = sum(abs(o - e) for o, e in zip(obs, BENFORD)) / 9
    chi2 = sum(n * (o - e) ** 2 / e for o, e in zip(obs, BENFORD))
    level = ("close conformity" if mad < 0.006 else "acceptable conformity" if mad < 0.012 else
             "marginal conformity" if mad < 0.015 else "nonconformity")
    flagged = mad >= 0.015
    return Finding(kind="anomaly", title=f"Benford first-digit test: {level} (MAD {mad:.4f}, n={n})",
                   detail=("First digits of reported figures depart from Benford's law (Nigrini's MAD > 0.015). Often "
                           "harmless in small or structured datasets, but worth a look at the tables driving it.")
                   if flagged else "Reported figures follow Benford's law.",
                   severity="low" if flagged else "info",
                   metrics={"mad": round(mad, 5), "chi2": round(chi2, 2), "n": n,
                            **{f"d{d}": round(o, 4) for d, o in zip(range(1, 10), obs)}},
                   needs_review=flagged)


SCREEN_INPUTS = {
    "Beneish M-score": ["revenue", "cost_of_revenue", "receivables", "total_current_assets", "ppe_net", "total_assets",
                        "depreciation_amortization", "sga", "net_income", "cfo"],
    "Gross-margin swing": ["revenue", "cost_of_revenue"],
    "Inventory growth vs revenue": ["revenue", "inventories"],
}
LABEL = {"cost_of_revenue": "cost of revenue", "sga": "SG&A", "ppe_net": "PP&E", "cfo": "operating cash flow",
         "depreciation_amortization": "D&A", "total_current_assets": "total current assets"}


def _not_run(facts, t, p, notes) -> list[Finding]:
    """Say which screens could not run and why, rather than leaving them out silently."""
    out = []
    for name, need in SCREEN_INPUTS.items():
        missing = [c for c in need if facts.get((c, t)) is None or facts.get((c, p)) is None]
        if not missing:
            continue
        if name == "Beneish M-score" and "gross_profit" in {k[0] for k in facts} and missing == ["cost_of_revenue"]:
            continue
        reason = notes.get("gross_margin") if "cost_of_revenue" in missing and notes.get("gross_margin") else \
            "not reported in the statements: " + ", ".join(LABEL.get(c, c.replace("_", " ")) for c in missing)
        out.append(Finding(kind="anomaly", title=f"{name} not computed", detail=reason[0].upper() + reason[1:] + ".",
                           severity="info"))
    return out


def run_anomalies(doc: Document, facts: dict, periods: list[str], notes: dict | None = None) -> list[Finding]:
    if len(periods) < 2:
        return []
    t, p = periods[0], periods[1]
    out = [f for f in [beneish(facts, t, p), accruals(facts, t, p), cash_conversion(facts, t), margin_swing(facts, t, p),
                       *growth_gaps(facts, t, p), benford(doc)] if f is not None]
    return out + _not_run(facts, t, p, notes or {})
