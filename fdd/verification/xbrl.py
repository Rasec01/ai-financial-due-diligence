"""
Tie extracted values to the filer's own inline XBRL tags: an independent source for the same
numbers. A disagreement means either the extraction picked the wrong row or the filing's
HTML and its XBRL disagree; both deserve a reviewer.
"""
from __future__ import annotations

from ..models import CheckResult, CheckStatus, FinancialValue

US_GAAP = {
    "revenue": ["us-gaap:Revenues", "us-gaap:RevenueFromContractWithCustomerExcludingAssessedTax", "us-gaap:SalesRevenueNet"],
    "cost_of_revenue": ["us-gaap:CostOfRevenue", "us-gaap:CostOfGoodsAndServicesSold"],
    "gross_profit": ["us-gaap:GrossProfit"],
    "operating_income": ["us-gaap:OperatingIncomeLoss"],
    "pretax_income": ["us-gaap:IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",
                      "us-gaap:IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments"],
    "income_tax": ["us-gaap:IncomeTaxExpenseBenefit"],
    "net_income": ["us-gaap:NetIncomeLoss"],
    "eps_basic": ["us-gaap:EarningsPerShareBasic"],
    "eps_diluted": ["us-gaap:EarningsPerShareDiluted"],
    "cash": ["us-gaap:CashAndCashEquivalentsAtCarryingValue"],
    "total_current_assets": ["us-gaap:AssetsCurrent"],
    "total_assets": ["us-gaap:Assets"],
    "total_current_liabilities": ["us-gaap:LiabilitiesCurrent"],
    "total_liabilities": ["us-gaap:Liabilities"],
    "total_equity": ["us-gaap:StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest", "us-gaap:StockholdersEquity"],
    "total_liabilities_and_equity": ["us-gaap:LiabilitiesAndStockholdersEquity"],
    "cfo": ["us-gaap:NetCashProvidedByUsedInOperatingActivities"],
    "cfi": ["us-gaap:NetCashProvidedByUsedInInvestingActivities"],
    "cff": ["us-gaap:NetCashProvidedByUsedInFinancingActivities"],
}


def tie_to_xbrl(values: list[FinancialValue], facts: list[dict]) -> list[CheckResult]:
    """For each extracted value, is there an XBRL fact with the mapped concept and the same amount?"""
    by_name: dict[str, list[dict]] = {}
    for f in facts:
        by_name.setdefault(f["name"], []).append(f)
    out = []
    for v in values:
        names = US_GAAP.get(v.concept)
        if not names:
            continue
        cands = [f for n in names for f in by_name.get(n, []) if f.get("period") in (None, v.period)]
        if not cands:
            continue          # the filer did not tag this concept for this period
        tol = 0.5 * v.scale if v.scale > 1 else 0.005
        match = next((f for f in cands if abs(abs(f["value"]) - abs(v.value)) <= tol), None)
        out.append(CheckResult(name=f"XBRL tie-out: {v.concept}", period=v.period,
                               status=CheckStatus.passed if match else CheckStatus.failed,
                               expected=match["value"] if match else cands[0]["value"], actual=v.value,
                               detail=(f"matches {match['name']} ({match['context']})" if match else
                                       f"no {names[0]} fact equals {v.value:,.0f}"),
                               citations=[v.citation]))
    return out
