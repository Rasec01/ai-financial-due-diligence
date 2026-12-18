"""
Figures for ratios and screens that the filing does not print as a single line.

Extraction reports only lines the filing prints, because that is what can be checked against the
page. Some ratios still need a figure the filing shows only in parts (Boeing prints cost of
products and cost of services but no total) or under another name (PepsiCo prints only net
interest expense). This module builds those figures for analysis only: each derived value keeps
the citation of every printed line it was built from and states how it was built. Where no honest
figure exists, it records why the ratio is not meaningful, so the report can say so instead of
leaving a blank or printing a misleading number.

Derived values never enter the extraction index, the evaluation or the question answering.
"""
from __future__ import annotations

import re

from ..models import FinancialValue, StatementType
from ..pipeline import Analysis

IS, BS = StatementType.income, StatementType.balance

COST_PART = re.compile(r"^cost of (products|product|services|service|sales|goods|revenues?|merchandise)\b", re.I)
INSURANCE_COST = re.compile(r"^(benefit costs|benefits expense|policyholder benefits|medical costs|health care costs|"
                            r"claims and benefits)\b", re.I)
NET_INTEREST = re.compile(r"^(net )?interest (expense|\(income\) expense|expense \(income\))?,? ?net|^net interest expense", re.I)


def _sum(concept: str, rows, statement, scale: float, how: str) -> dict[str, FinancialValue]:
    out = {}
    periods = set.intersection(*(set(p for p, v in r.values.items() if v is not None) for r in rows))
    for p in periods:
        total = sum(abs(r.values[p]) for r in rows)
        cits = [r.citations[p] for r in rows]
        out[p] = FinancialValue(concept=concept, statement=statement, period=p, value=total * scale, reported=total,
                                scale=scale, label=" + ".join(r.label for r in rows), citation=cits[0],
                                components=cits, derivation=how)
    return out


def analysis_facts(a: Analysis) -> tuple[dict, dict[str, str]]:
    """(facts including derived values, {ratio or concept: reason it is not meaningful})."""
    facts = dict(a.index)
    notes: dict[str, str] = {}
    have = lambda c: any(k[0] == c for k in facts)  # noqa: E731
    inc, bal = a.statements.get(IS), a.statements.get(BS)

    if inc:
        if any(INSURANCE_COST.match(r.label) for r in inc.rows):
            # revenue includes insurance premiums whose direct cost is shown as benefit costs, not cost of revenue
            for k in [k for k in facts if k[0] in ("cost_of_revenue", "gross_profit")]:
                del facts[k]
            notes["gross_margin"] = ("not meaningful: revenue includes insurance premiums, and their direct cost "
                                     "(benefit costs) is reported outside cost of revenue")
        elif not have("cost_of_revenue") and not have("gross_profit"):
            parts = [r for r in inc.rows if COST_PART.match(r.label) and not r.label.lower().startswith("total")]
            if len(parts) >= 2:
                for p, v in _sum("cost_of_revenue", parts, IS, inc.scale,
                                 "sum of the cost lines printed on the income statement").items():
                    facts[("cost_of_revenue", p)] = v
            else:
                notes["gross_margin"] = "not reported: the income statement shows no cost of revenue"
        if not have("interest_expense"):
            row = next((r for r in inc.rows if NET_INTEREST.match(r.label)), None)
            if row:
                for p, val in row.values.items():
                    if val is not None:
                        facts[("interest_expense", p)] = FinancialValue(
                            concept="interest_expense", statement=IS, period=p, value=abs(val) * inc.scale,
                            reported=val, scale=inc.scale, label=row.label, citation=row.citations[p],
                            components=[row.citations[p]], derivation="the net interest line as printed, net of interest income")
            else:
                notes["interest_coverage"] = "not reported: interest expense is not shown on the income statement"
        if not have("operating_income"):
            notes["operating_margin"] = "not reported: the income statement has no operating income line"
            for p in {k[1] for k in facts if k[0] == "pretax_income"}:
                pt, ie = facts.get(("pretax_income", p)), facts.get(("interest_expense", p))
                if pt and ie:
                    facts[("ebit", p)] = FinancialValue(
                        concept="ebit", statement=IS, period=p, value=pt.value + ie.value, reported=pt.reported,
                        scale=pt.scale, label="pre-tax income + interest expense", citation=pt.citation,
                        components=[pt.citation, ie.citation], derivation="pre-tax income + interest expense")

    if bal and not have("inventories"):
        base = min(r.indent for r in bal.rows)
        parts = [r for r in bal.rows if re.search(r"inventor", r.section, re.I) and r.indent > base + 2
                 and not r.label.lower().startswith("total")]
        if len(parts) >= 2:
            for p, v in _sum("inventories", parts, BS, bal.scale,
                             "sum of the inventory components printed on the balance sheet").items():
                facts[("inventories", p)] = v

    if bal and not have("long_term_debt"):
        parts = [r for r in bal.rows if re.search(r"non-?current|long-term", r.section, re.I)
                 and re.match(r"^(recourse|non-recourse|senior|secured|unsecured|subordinated)?\s*(debt|notes|borrowings)\b", r.label, re.I)]
        if parts:
            for p, v in _sum("long_term_debt", parts, BS, bal.scale,
                             "sum of the non-current debt lines printed on the balance sheet").items():
                facts[("long_term_debt", p)] = v

    for p in {k[1] for k in facts if k[0] == "total_equity"}:
        if facts[("total_equity", p)].value <= 0:
            notes[f"debt_to_equity:{p}"] = "n.m.: total equity is negative"
            notes[f"return_on_equity:{p}"] = "n.m.: total equity is negative"
    return facts, notes
