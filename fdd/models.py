"""
Typed data model. Everything the system says about a filing is a Pydantic object that
carries a Citation back to the exact place in the source document, so any number in
any output can be checked against the filing by a person or by `verification.citations`.
"""
from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field


# ---------------------------------------------------------------- source documents
class BBox(BaseModel):
    x0: float
    y0: float
    x1: float
    y1: float


class Line(BaseModel):
    """One visual line of text on a page. `start`/`end` are offsets into Page.text."""
    id: str                      # "p48-l12"
    text: str
    start: int
    end: int
    bbox: BBox
    word_boxes: list[tuple[int, int, BBox]] = Field(default_factory=list)   # (start, end) within line text


class Page(BaseModel):
    number: int                  # 1-based, as a reader would cite it
    width: float
    height: float
    text: str
    lines: list[Line]


class Document(BaseModel):
    id: str
    name: str
    company: str | None = None
    form: str | None = None      # 10-K, 10-Q, ...
    fiscal_year: int | None = None
    source_path: str | None = None
    sha256: str | None = None
    pages: list[Page]
    xbrl_facts: list[dict] = Field(default_factory=list)   # inline XBRL facts, when the source is an iXBRL filing

    def page(self, number: int) -> Page:
        return self.pages[number - 1]

    def line(self, line_id: str) -> Line:
        p = int(line_id.split("-")[0][1:])
        for ln in self.page(p).lines:
            if ln.id == line_id:
                return ln
        raise KeyError(line_id)


class Citation(BaseModel):
    """A verbatim span in a document: page text[start:end] == quote."""
    doc_id: str
    page: int
    line_id: str | None = None
    start: int                   # offset in Page.text
    end: int
    quote: str
    bbox: BBox | None = None


# ---------------------------------------------------------------- financial statements
class StatementType(str, Enum):
    income = "income_statement"
    balance = "balance_sheet"
    cash_flow = "cash_flow"


class LineItem(BaseModel):
    """A raw statement row as printed, with one value per period column."""
    label: str
    values: dict[str, float | None]           # period label -> value in units of `scale`
    citations: dict[str, Citation]
    line_id: str
    indent: float = 0.0
    section: str = ""            # nearest heading above the row, e.g. "Basic earnings per share:"


class FinancialValue(BaseModel):
    concept: str                 # canonical concept, e.g. "revenue"
    statement: StatementType
    period: str                  # "2022", "2021-12-31", ...
    value: float                 # in units (scale applied), e.g. dollars
    reported: float              # as printed
    scale: float                 # 1e6 for "in millions"
    unit: str = "USD"
    label: str                   # label as printed in the filing
    citation: Citation
    confidence: float = 1.0
    components: list[Citation] = []      # derived values only: every printed line the figure was built from
    derivation: str | None = None        # derived values only: how the figure was built


class Statement(BaseModel):
    type: StatementType
    title: str
    pages: list[int]
    periods: list[str]
    scale: float
    rows: list[LineItem]
    values: list[FinancialValue]


class CheckStatus(str, Enum):
    passed = "pass"
    failed = "fail"
    skipped = "skipped"


class CheckResult(BaseModel):
    name: str
    status: CheckStatus
    period: str | None = None
    expected: float | None = None
    actual: float | None = None
    difference: float | None = None
    tolerance: float | None = None
    detail: str = ""
    citations: list[Citation] = Field(default_factory=list)


# ---------------------------------------------------------------- findings
Severity = Literal["info", "low", "medium", "high"]


class Finding(BaseModel):
    kind: str                    # "anomaly", "covenant", "contradiction", "mdna", ...
    title: str
    detail: str
    severity: Severity = "info"
    metrics: dict[str, float | str | None] = Field(default_factory=dict)
    citations: list[Citation] = Field(default_factory=list)
    needs_review: bool = False


class Covenant(BaseModel):
    metric: str                  # "leverage_ratio", "interest_coverage", "debt_to_capitalization", ...
    direction: Literal["max", "min"]
    threshold: float | None      # None when the filing names the covenant but not its level
    threshold_text: str
    facility: str | None = None
    in_compliance_stated: bool | None = None
    sentence: str
    citation: Citation
    confidence: float = 0.0


# ---------------------------------------------------------------- QA and verification
class Claim(BaseModel):
    text: str
    citations: list[Citation] = Field(default_factory=list)


class ClaimVerdict(BaseModel):
    claim: str
    status: Literal["supported", "unsupported", "contradicted", "unverifiable"]
    numbers_checked: list[dict] = Field(default_factory=list)
    reasons: list[str] = Field(default_factory=list)


class Answer(BaseModel):
    question: str
    answer: str
    method: Literal["structured", "extractive", "llm", "abstain"]
    value: float | None = None
    claims: list[Claim] = Field(default_factory=list)
    evidence: list[Citation] = Field(default_factory=list)
    calculation: str | None = None
    verdicts: list[ClaimVerdict] = Field(default_factory=list)
    verified: bool = False
    confidence: float = 0.0
    review_id: int | None = None


class ReviewItem(BaseModel):
    id: int | None = None
    doc_id: str
    kind: str                    # "value", "answer", "covenant", "finding"
    reason: str
    payload: dict
    status: Literal["pending", "approved", "corrected", "rejected"] = "pending"
    reviewer: str | None = None
    correction: dict | None = None
    notes: str | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    decided_at: datetime | None = None
