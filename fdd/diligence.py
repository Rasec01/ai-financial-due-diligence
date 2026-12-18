"""
The full due-diligence pass over one filing: statements and identity checks, anomaly screens,
covenants and headroom, MD&A tone and claims, contradictions. Every finding that needs a
person goes to the review queue.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .analysis.anomalies import run_anomalies
from .analysis.contradictions import check_claims, check_statements
from .analysis.derived import analysis_facts
from .analysis.covenants import covenant_headroom, extract_covenants
from .analysis.mdna import analyse_mdna
from .models import Covenant, Finding
from .pipeline import Analysis
from .review.queue import ReviewQueue


@dataclass
class Diligence:
    analysis: Analysis
    anomalies: list[Finding]
    covenants: list[Covenant]
    covenant_findings: list[Finding]
    mdna_pages: list[int]
    mdna_tone: dict
    mdna_findings: list[Finding]
    tied_claims: list[dict]
    contradictions: list[Finding]
    review_ids: list[int] = field(default_factory=list)
    facts: dict = field(default_factory=dict)       # statement values plus figures derived for ratios
    notes: dict = field(default_factory=dict)       # ratios that are not meaningful, and why

    @property
    def findings(self) -> list[Finding]:
        return self.anomalies + self.covenant_findings + self.contradictions + self.mdna_findings

    def summary(self) -> dict:
        a = self.analysis
        checks = {s: sum(c.status.value == s for c in a.checks) for s in ("pass", "fail", "skipped")}
        return {
            "doc_id": a.doc.id, "company": a.doc.company, "form": a.doc.form, "pages": len(a.doc.pages), "sha256": a.doc.sha256,
            "periods": a.periods, "statements": {k.value: v.pages for k, v in a.statements.items()},
            "values_extracted": len(a.values), "checks": checks,
            "anomalies_flagged": sum(f.needs_review for f in self.anomalies),
            "covenants": len(self.covenants), "contradictions": len(self.contradictions),
            "mdna_claims_tied": len(self.tied_claims), "review_items": len(self.review_ids),
        }


def run_diligence(analysis: Analysis, review_queue: ReviewQueue | None = None) -> Diligence:
    doc, facts, periods = analysis.doc, analysis.index, analysis.periods
    afacts, notes = analysis_facts(analysis)
    anomalies = run_anomalies(doc, afacts, periods, notes)
    covs = extract_covenants(doc)
    cov_findings = covenant_headroom(covs, facts, periods[0]) if periods else []
    pages, tone, claims, mdna_findings = analyse_mdna(doc)
    tied: list[dict] = []
    contradictions = check_claims(claims, facts, periods, doc.id, tied) + check_statements(analysis.checks, facts, periods)
    d = Diligence(analysis, anomalies, covs, cov_findings, pages, tone, mdna_findings, tied, contradictions,
                  facts=afacts, notes=notes)
    if review_queue is not None:
        for f in d.findings:
            if f.needs_review:
                d.review_ids.append(review_queue.add(doc.id, "finding", f.title, f.model_dump(mode="json")))
        for c in covs:
            if c.confidence < 0.8:
                d.review_ids.append(review_queue.add(doc.id, "covenant", "low-confidence covenant extraction",
                                                     c.model_dump(mode="json")))
        for v in analysis.values:
            if v.confidence < 0.8:
                d.review_ids.append(review_queue.add(doc.id, "value", "value used in a failing accounting identity",
                                                     v.model_dump(mode="json")))
    return d
