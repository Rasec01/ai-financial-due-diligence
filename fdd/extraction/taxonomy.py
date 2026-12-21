"""
Canonical concepts and the label patterns that identify them in primary statements.

Patterns are tried in order and the first row that matches wins, so specific patterns
(e.g. "net income attributable to <company>") come before general ones ("net income").
A concept may also be marked `prefer_last` when the total appears after its components.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from ..models import StatementType


@dataclass
class Concept:
    name: str
    statement: StatementType
    patterns: list[str]
    exclude: list[str] = field(default_factory=list)
    description: str = ""

    def __post_init__(self):
        self._pat = [re.compile(p, re.I) for p in self.patterns]
        self._exc = [re.compile(p, re.I) for p in self.exclude]

    def match(self, label: str) -> int | None:
        """Rank of the first matching pattern (lower is better), or None."""
        if any(e.search(label) for e in self._exc):
            return None
        for i, p in enumerate(self._pat):
            if p.search(label):
                return i
        return None


IS, BS, CF = StatementType.income, StatementType.balance, StatementType.cash_flow

CONCEPTS: list[Concept] = [
    # ---------------------------------------------------------------- income statement
    Concept("revenue", IS, [r"^total (net )?revenues?$", r"^(net )?revenues?$", r"^net sales$", r"^total net sales$",
                            r"^revenues?,? net$", r"^net revenue$", r"^total revenues?", r"^(net )?sales to customers$",
                            r"^(total )?(net )?operating revenues?$", r"^sales$"],
            description="Total revenue / net sales"),
    Concept("cost_of_revenue", IS, [r"^total cost of (sales|revenues?|goods sold)", r"^cost of (sales|revenues?|goods sold)$",
                                    r"^cost of (sales|revenues?)", r"^cost of products and services",
                                    r"^cost of (products|goods) sold$"],
            exclude=[r"excluding"], description="Cost of sales / cost of revenue"),
    Concept("gross_profit", IS, [r"^gross (profit|margin)$", r"^gross (profit|margin)"]),
    Concept("sga", IS, [r"^selling,? general,? (and|&) administrative", r"^marketing, general,? and administrative",
                        r"^selling,? marketing,? (and|&) administrative", r"^general and administrative( expenses?)?$"]),
    Concept("rnd", IS, [r"^research(,| and) development", r"^research and development", r"^product development$"]),
    Concept("operating_income", IS, [r"^operating (income|profit|loss|\(loss\)|income \(loss\))$",
                                     r"^(income|earnings|\(loss\)/earnings|\(loss\)/income|loss) from operations$",
                                     r"^operating (income|profit)", r"^(\(loss\)/)?(earnings|income) from operations"],
            exclude=[r"discontinued", r"before"]),
    Concept("interest_expense", IS, [r"^interest expense(, net)?$", r"^interest and debt expense$",
                                     r"^interest expense"], exclude=[r"capital interest|boeing capital|income"]),
    Concept("pretax_income", IS, [r"^(income|earnings|\(loss\)/income|\(loss\)/earnings|loss|\(loss\) income|income \(loss\)) "
                                  r"(from continuing operations )?before (provision for )?income tax(es)?",
                                  r"before (provision for )?income tax", r"before (provision for )?taxes( on income)?",
                                  r"before (income )?tax (expense|provision)"]),
    Concept("income_tax", IS, [r"^(provision for|\(provision\)/benefit from|income tax \(expense\)/benefit|"
                               r"\(provision for\) benefit from) income taxes", r"^income tax (expense|provision|benefit)",
                               r"^provision for (income )?taxes", r"^income tax"],
            exclude=[r"before"]),
    Concept("net_income", IS, [r"^net (income|earnings|\(loss\)|loss|income \(loss\))( attributable| applicable) to (?!noncontrolling|non-controlling)",
                               r"^net (income|earnings|loss)$", r"^net income \(loss\)$"],
            exclude=[r"noncontrolling interests?$", r"per (common )?share", r"comprehensive"],
            description="Net income attributable to the parent's shareholders"),
    Concept("net_income_total", IS, [r"^net (income|earnings|loss|\(loss\)|income \(loss\)|\(loss\) income)( including noncontrolling interests?)?$"],
            description="Net income before attribution to noncontrolling interests (used for cross-statement checks)"),
    Concept("eps_basic", IS, [r"basic.*(earnings|income|loss).*per (common )?share|(earnings|income|loss) per (common )?share.*basic",
                              r"^basic( earnings per share)?$",
                              r"^\[basic eps\] net (income|earnings|loss|income \(loss\))( attributable| applicable)"],
            exclude=[r"continuing|discontinued"]),
    Concept("eps_diluted", IS, [r"diluted.*(earnings|income|loss).*per (common )?share|(earnings|income|loss) per (common )?share.*diluted",
                                r"^diluted( earnings per share)?$",
                                r"^\[diluted eps\] net (income|earnings|loss|income \(loss\))( attributable| applicable)"],
            exclude=[r"continuing|discontinued"]),
    # ---------------------------------------------------------------- balance sheet
    Concept("cash", BS, [r"^cash and cash equivalents$", r"^cash and (cash )?equivalents"],
            exclude=[r"restricted|beginning|end of|increase|decrease"]),
    Concept("receivables", BS, [r"^(accounts|trade) receivables?(, net|—net| - net)?", r"^receivables,? net",
                                r"^accounts and notes receivable", r"^receivables"],
            exclude=[r"related part|non-?current|long-term|other receivables"]),
    Concept("inventories", BS, [r"^total inventor(y|ies)", r"^(merchandise )?inventor(y|ies)(, net)?$"],
            exclude=[r"increase|decrease"]),
    Concept("total_current_assets", BS, [r"^total current assets"]),
    Concept("ppe_net", BS, [r"^property,? (plant|and) (and )?equipment,?( -)? net", r"^property and equipment,?( -)? net",
                            r"^(net )?property,? plant(,)? and equipment(—|-|,)?\s?net", r"^property, plant and equipment$",
                            r"^property,? (plant )?and equipment", r"^net property"],
            exclude=[r"gross|purchases|additions|proceeds|less"]),
    Concept("goodwill", BS, [r"^goodwill$", r"^goodwill"], exclude=[r"impairment|and other intangible"]),
    Concept("total_assets", BS, [r"^total assets$"]),
    Concept("accounts_payable", BS, [r"^(trade )?accounts payable$", r"^trade payables$", r"^accounts payable,? (net|trade)$",
                                     r"^(trade )?accounts payable"],
            exclude=[r"related|and other|accrued"]),
    Concept("short_term_debt", BS, [r"^short-term (debt|borrowings)", r"^current (portion|maturities) of long-term debt",
                                    r"^short-term debt obligations", r"^current portion of"],
            exclude=[r"operating lease|finance lease"]),
    Concept("total_current_liabilities", BS, [r"^total current liabilities"]),
    Concept("long_term_debt", BS, [r"^long-term debt(,| -|—)? (net|less current)", r"^long-term debt$",
                                   r"^long-term debt obligations", r"^long-term debt"],
            exclude=[r"^current (portion|maturities)|operating lease|due within|proceeds|repayment|payments? of|issuance"]),
    Concept("total_liabilities", BS, [r"^total liabilities$"]),
    Concept("total_equity", BS, [r"^total (equity|deficit|equity \(deficit\))$",
                                 r"^total (shareholders'?|stockholders'?|shareowners'?|shareholders’|stockholders’|shareowners’) "
                                 r"(equity|\(deficit\)|deficit|equity \(deficit\))$",
                                 r"^total .*(shareholders|stockholders|shareowners).*(equity|deficit)"],
            exclude=[r"liabilities"], description="Total equity, including noncontrolling interests where the filing reports them"),
    Concept("total_liabilities_and_equity", BS, [r"^total liabilities(,)? (and|&) .*(equity|deficit)",
                                                 r"^total liabilities, redeemable"]),
    # ---------------------------------------------------------------- cash flow
    Concept("cf_net_income", CF, [r"^net (income|earnings|loss|\(loss\)|income \(loss\)|\(loss\) income)( including noncontrolling interests?)?$"],
            description="Net income opening the cash-flow statement"),
    Concept("depreciation_amortization", CF, [r"^depreciation and amortization", r"^depreciation, amortization",
                                              r"^depreciation$"]),
    Concept("cfo", CF, [r"^net cash (provided|used|\(used\)|from|provided by \(used in\)|provided by/\(used in\)|\(used\)/provided)"
                        r".*operating activities", r"operating activities$", r"^net cash (from|provided by|used in|\(used in\))( \(used in\)| \(provided by\))? operations$"],
            exclude=[r"discontinued|adjustments|changes in"]),
    Concept("capex", CF, [r"^(purchases? of|payments for|payments to acquire|capital expenditures|additions to) "
                          r"(property|plant|property,? plant|capital)", r"^capital (spending|expenditures)",
                          r"^property,? plant,? and equipment (additions|expenditures)", r"^purchases of property"],
            exclude=[r"proceeds|sale"]),
    Concept("cfi", CF, [r"^net cash (provided|used|\(used\)|from|provided by \(used in\)|\(used\)/provided|used in\)).*investing activities",
                        r"investing activities$", r"^net cash (from|provided by|used in|\(used in\))( \(used in\)| \(provided by\))? investing$"],
            exclude=[r"discontinued"]),
    Concept("cff", CF, [r"^net cash (provided|used|\(used\)|from|provided by \(used in\)|\(used\)/provided).*financing activities",
                        r"financing activities$", r"^net cash (from|provided by|used in|\(used in\))( \(used in\)| \(provided by\))? financing$"],
            exclude=[r"discontinued"]),
    Concept("fx_effect", CF, [r"^effect of (foreign )?(currency )?exchange rate", r"^(foreign )?(currency )?exchange rate (effect|changes)",
                              r"effect of exchange rate"]),
    Concept("cash_reclassified", CF, [r"cash.*(held[- ]for[- ]sale|discontinued operations?)",
                                      r"(held[- ]for[- ]sale|discontinued operations?).*\bcash\b"],
            exclude=[r"^net cash|activities|proceeds|beginning|end of|ending$"],
            description="Change in cash classified as held for sale or in discontinued operations, shown between the "
                        "activity totals and the net change in cash"),
    Concept("net_change_cash", CF, [r"^net (increase|decrease|\(decrease\)|change|\(decrease\)/increase|increase/\(decrease\)|"
                                    r"increase \(decrease\)|decrease\)/increase).*cash",
                                    r"^(increase|decrease|\(decrease\)|\(decrease\) increase|increase \(decrease\)|"
                                    r"\(decrease\)/increase|increase/\(decrease\)) in cash",
                                    r"^total (increase|decrease|\(decrease\)|increase \(decrease\)|change).*cash"],
            exclude=[r"held[- ]for[- ]sale|discontinued"]),
    Concept("cash_begin", CF, [r"cash.*(beginning of|at beginning|balance at beginning)", r"beginning of (the )?(fiscal )?(year|period)",
                               r"^cash.*,? beginning$"]),
    Concept("cash_end", CF, [r"cash.*(end of|at end|balance at end)", r"end of (the )?(fiscal )?(year|period)",
                             r"^cash.*,? ending$"]),
]

BY_NAME = {c.name: c for c in CONCEPTS}
# concepts used internally for consistency checks, not part of the annotated gold set
INTERNAL = {"net_income_total", "cf_net_income", "short_term_debt", "cash_reclassified"}


def normalise_label(label: str) -> str:
    s = label.replace("’", "'").replace("–", "-").replace("—", "-")
    s = re.sub(r"\s+", " ", s).strip(" :$")
    s = re.sub(r"\(note \d+\)|\(notes? [\d, and]+\)", "", s, flags=re.I).strip()
    return s
