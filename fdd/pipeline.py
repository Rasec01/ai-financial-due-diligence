"""Document -> analysis, in one place, with a disk cache keyed by the file's SHA-256."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path

from .extraction.statements import extract_statements, value_index
from .models import CheckResult, Document, FinancialValue, Statement, StatementType
from .parsing.pdf import parse_pdf
from .verification.identities import run_checks

CACHE = Path(".cache")


def load_document(path: str | Path, doc_id: str | None = None, cache: bool = True) -> Document:
    path = Path(path)
    if path.suffix.lower() in (".htm", ".html", ".xhtml"):
        from .parsing.html import parse_html
        return parse_html(path, doc_id)
    if not cache:
        return parse_pdf(path, doc_id)
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    f = CACHE / f"{sha[:16]}.json"
    if f.exists():
        try:
            doc = Document.model_validate_json(f.read_text(encoding="utf-8"))
            if doc_id:
                doc.id = doc_id
            return doc
        except (ValueError, UnicodeDecodeError):
            f.unlink()          # a cache file left incomplete by an interrupted write: rebuild it
    doc = parse_pdf(path, doc_id)
    CACHE.mkdir(exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_text(doc.model_dump_json(), encoding="utf-8")
    tmp.replace(f)              # atomic: a crash never leaves a half-written cache file
    return doc


@dataclass
class Analysis:
    doc: Document
    statements: dict[StatementType, Statement]
    index: dict[tuple[str, str], FinancialValue]
    checks: list[CheckResult]
    extras: dict = field(default_factory=dict)

    @property
    def values(self) -> list[FinancialValue]:
        return [v for st in self.statements.values() for v in st.values]

    @property
    def periods(self) -> list[str]:
        return sorted({v.period for v in self.values}, reverse=True)


def analyse(doc: Document) -> Analysis:
    sts = extract_statements(doc)
    idx = value_index(sts)
    checks = run_checks(sts, idx)
    if doc.xbrl_facts:
        from .verification.xbrl import tie_to_xbrl
        checks += tie_to_xbrl([v for st in sts.values() for v in st.values], doc.xbrl_facts)
    # a value involved in a failing accounting identity is less certain: lower its confidence so that
    # answers built on it go to human review
    failing = {(c.page, c.start) for chk in checks if chk.status.value == "fail" for c in chk.citations}
    for v in idx.values():
        if (v.citation.page, v.citation.start) in failing:
            v.confidence = 0.6
    return Analysis(doc, sts, idx, checks)
