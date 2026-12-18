"""
Accounting identities as an independent check on extraction.

An extraction error almost always breaks an identity that the filing itself satisfies:
a misread digit breaks assets = liabilities + equity, a wrong column breaks the cash
roll-forward. Checks use a tolerance of a few units of the stated scale, because the
filing's own figures are rounded.
"""
from __future__ import annotations

from ..models import CheckResult, CheckStatus, FinancialValue, Statement, StatementType


def _get(idx, concept, period) -> FinancialValue | None:
    return idx.get((concept, period))


def _check(name, period, parts: list[tuple[float, FinancialValue | None]], total: FinancialValue | None,
           tol_units: float, detail: str) -> CheckResult:
    """sum(sign * part) == total, within tol_units of the statement's scale."""
    if total is None or any(p is None for _, p in parts):
        missing = [n for n, p in ([("total", total)] + [(f"part{i}", p) for i, (_, p) in enumerate(parts)]) if p is None]
        return CheckResult(name=name, period=period, status=CheckStatus.skipped, detail=f"missing {', '.join(missing)}")
    expected = sum(s * p.value for s, p in parts)
    scale = total.scale or 1.0
    tol = tol_units * scale
    diff = total.value - expected
    return CheckResult(name=name, period=period, status=CheckStatus.passed if abs(diff) <= tol else CheckStatus.failed,
                       expected=expected, actual=total.value, difference=diff, tolerance=tol, detail=detail,
                       citations=[total.citation] + [p.citation for _, p in parts])


def run_checks(statements: dict[StatementType, Statement], idx: dict) -> list[CheckResult]:
    out: list[CheckResult] = []
    periods = sorted({p for st in statements.values() for p in st.periods}, reverse=True)
    for per in periods:
        g = lambda c: _get(idx, c, per)  # noqa: E731
        if StatementType.balance in statements and per in statements[StatementType.balance].periods:
            out.append(_check("Balance sheet balances (total assets = total liabilities and equity)", per,
                              [(1, g("total_liabilities_and_equity"))], g("total_assets"), 1,
                              "Total assets must equal total liabilities and equity."))
            if g("total_liabilities") is not None and g("total_equity") is not None:
                chk = _check("Liabilities + equity = total liabilities and equity", per,
                             [(1, g("total_liabilities")), (1, g("total_equity"))], g("total_liabilities_and_equity"), 2,
                             "Fails legitimately when redeemable or mezzanine equity sits between liabilities and equity.")
                out.append(chk)
        if StatementType.income in statements and per in statements[StatementType.income].periods:
            if g("gross_profit") is not None:
                out.append(_check("Gross profit = revenue - cost of revenue", per,
                                  [(1, g("revenue")), (-1, g("cost_of_revenue"))], g("gross_profit"), 1, ""))
        if StatementType.cash_flow in statements and per in statements[StatementType.cash_flow].periods:
            out.append(_check("Cash roll-forward (beginning + net change = ending)", per,
                              [(1, g("cash_begin")), (1, g("net_change_cash"))], g("cash_end"), 1, ""))
            parts = [(1, g("cfo")), (1, g("cfi")), (1, g("cff"))] + \
                [(1, g(c)) for c in ("fx_effect", "cash_reclassified") if g(c)]
            out.append(_check("Net change in cash = operating + investing + financing (+ exchange-rate effect, "
                              "+ cash reclassified as held for sale)", per, parts, g("net_change_cash"), 2,
                              "Can fail legitimately when discontinued operations are shown in a separate section."))
            # ending cash in the cash-flow statement vs cash on the balance sheet
            bs_cash, cf_end = g("cash"), g("cash_end")
            if bs_cash and cf_end:
                restricted = "restricted" in cf_end.label.lower()
                diff = cf_end.value - bs_cash.value
                ok = abs(diff) <= cf_end.scale
                status = CheckStatus.passed if ok else (CheckStatus.skipped if restricted and diff > 0 else CheckStatus.failed)
                out.append(CheckResult(name="Cash-flow ending cash ties to balance-sheet cash", period=per,
                                       status=status, expected=bs_cash.value,
                                       actual=cf_end.value, difference=diff, tolerance=cf_end.scale,
                                       detail=("Not comparable: cash-flow figure includes restricted cash" if restricted and diff else ""),
                                       citations=[bs_cash.citation, cf_end.citation]))
    return out
