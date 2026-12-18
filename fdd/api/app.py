"""
REST API.

    uvicorn fdd.api.app:app --reload
    open http://127.0.0.1:8000/docs

Upload a filing, read its statements with citations, ask questions, verify any answer (for
example one written by an LLM elsewhere) against the filing, read the findings, and work
the human-review queue.
"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel, Field

from ..diligence import Diligence, run_diligence
from ..models import Answer, Citation, ClaimVerdict, Covenant, Finding, FinancialValue, ReviewItem
from ..parsing.pdf import render_page_png
from ..pipeline import Analysis, analyse, load_document
from ..qa.answer import LLMClient, ask
from ..report.html import render_report
from ..retrieval.index import VectorIndex
from ..review.queue import ReviewQueue
from ..verification.citations import verify_citation
from ..verification.grounding import is_hallucination, verify_answer

app = FastAPI(title="AI Financial Due Diligence", version="0.1.0",
              description="Verifiable extraction and analysis of company filings. Every figure carries a citation "
                          "to the source page, and every answer is checked against the filing before it is returned.")
UPLOADS = Path(os.environ.get("FDD_UPLOADS", tempfile.gettempdir())) / "fdd_uploads"
UPLOADS.mkdir(parents=True, exist_ok=True)
QUEUE = ReviewQueue(os.environ.get("FDD_REVIEW_DB", "review.db"))
_DOCS: dict[str, tuple[Analysis, Diligence, VectorIndex | None]] = {}


def _get(doc_id: str):
    if doc_id not in _DOCS:
        raise HTTPException(404, f"unknown document {doc_id}; upload it first")
    return _DOCS[doc_id]


def _register(path: Path, doc_id: str | None = None) -> str:
    doc = load_document(path, doc_id)
    a = analyse(doc)
    d = run_diligence(a, QUEUE)
    _DOCS[doc.id] = (a, d, None)
    return doc.id


def _index(doc_id: str) -> VectorIndex:
    a, d, idx = _get(doc_id)
    if idx is None:
        idx = VectorIndex(a.doc)
        _DOCS[doc_id] = (a, d, idx)
    return idx


# ---------------------------------------------------------------- schemas
class DocumentSummary(BaseModel):
    doc_id: str
    company: str | None
    form: str | None
    pages: int
    sha256: str | None
    periods: list[str]
    statements: dict[str, list[int]]
    values_extracted: int
    checks: dict[str, int]
    anomalies_flagged: int
    covenants: int
    contradictions: int
    mdna_claims_tied: int
    review_items: int


class AskRequest(BaseModel):
    question: str = Field(examples=["What was gross margin in 2022?"])
    mode: Literal["auto", "structured", "extractive", "llm"] = "auto"


class VerifyRequest(BaseModel):
    answer: str = Field(description="Free-text answer to check, e.g. from an LLM")
    citations: list[Citation] = Field(default_factory=list, description="Citations the answer relies on")


class VerifyResponse(BaseModel):
    verdicts: list[ClaimVerdict]
    hallucination: bool
    citations_valid: list[bool]


class Decision(BaseModel):
    status: Literal["approved", "corrected", "rejected"]
    reviewer: str
    correction: dict | None = None
    notes: str | None = None


# ---------------------------------------------------------------- documents
@app.post("/documents", response_model=DocumentSummary, summary="Upload a filing (PDF or HTML/iXBRL)")
async def upload(file: UploadFile = File(...)):
    suffix = Path(file.filename or "filing.pdf").suffix.lower()
    if suffix not in (".pdf", ".htm", ".html", ".xhtml"):
        raise HTTPException(415, "upload a PDF or an HTML/iXBRL filing")
    dest = UPLOADS / Path(file.filename).name
    dest.write_bytes(await file.read())
    doc_id = _register(dest)
    return _DOCS[doc_id][1].summary()


@app.get("/documents", response_model=list[DocumentSummary])
def list_documents():
    return [d.summary() for _, d, _ in _DOCS.values()]


@app.get("/documents/{doc_id}", response_model=DocumentSummary)
def get_document(doc_id: str):
    return _get(doc_id)[1].summary()


@app.get("/documents/{doc_id}/statements", response_model=list[FinancialValue],
         summary="Canonical statement values, each with its citation")
def statements(doc_id: str, concept: str | None = None, period: str | None = None):
    a = _get(doc_id)[0]
    return [v for v in a.values if (concept is None or v.concept == concept) and (period is None or v.period == period)]


@app.get("/documents/{doc_id}/checks", summary="Accounting identities and XBRL tie-outs")
def checks(doc_id: str):
    return _get(doc_id)[0].checks


@app.get("/documents/{doc_id}/anomalies", response_model=list[Finding])
def anomalies(doc_id: str):
    return _get(doc_id)[1].anomalies


@app.get("/documents/{doc_id}/covenants", response_model=list[Covenant])
def covenants(doc_id: str):
    return _get(doc_id)[1].covenants


@app.get("/documents/{doc_id}/mdna")
def mdna(doc_id: str):
    d = _get(doc_id)[1]
    return {"pages": d.mdna_pages, "tone": d.mdna_tone, "tied_claims": d.tied_claims,
            "drivers": [f for f in d.mdna_findings if f.kind == "mdna_driver"]}


@app.get("/documents/{doc_id}/contradictions", response_model=list[Finding])
def contradictions(doc_id: str):
    return _get(doc_id)[1].contradictions


@app.post("/documents/{doc_id}/ask", response_model=Answer,
          summary="Answer a question; numbers come from cited cells and every claim is verified")
def ask_question(doc_id: str, req: AskRequest):
    a = _get(doc_id)[0]
    llm = None
    if req.mode in ("auto", "llm") and os.environ.get("ANTHROPIC_API_KEY"):
        llm = LLMClient()
    if req.mode == "llm" and llm is None:
        raise HTTPException(400, "LLM mode needs ANTHROPIC_API_KEY")
    return ask(req.question, a, _index(doc_id), mode=req.mode, llm=llm, review_queue=QUEUE)


@app.post("/documents/{doc_id}/verify", response_model=VerifyResponse,
          summary="Check any answer against the filing: citations, numbers, periods, statements")
def verify(doc_id: str, req: VerifyRequest):
    a = _get(doc_id)[0]
    verdicts = verify_answer(a.doc, req.answer, req.citations, a.index)
    return VerifyResponse(verdicts=verdicts, hallucination=is_hallucination(verdicts),
                          citations_valid=[verify_citation(a.doc, c).ok for c in req.citations])


@app.get("/documents/{doc_id}/report", response_class=HTMLResponse, summary="Source-linked HTML report")
def report(doc_id: str):
    return render_report(_get(doc_id)[1])


@app.get("/documents/{doc_id}/pages/{page}.png", summary="Page image, for a source viewer")
def page_png(doc_id: str, page: int):
    a = _get(doc_id)[0]
    if not a.doc.source_path or not a.doc.source_path.lower().endswith(".pdf"):
        raise HTTPException(404, "page images are available for PDF filings")
    if not 1 <= page <= len(a.doc.pages):
        raise HTTPException(404, "no such page")
    return Response(render_page_png(a.doc.source_path, page), media_type="image/png")


# ---------------------------------------------------------------- review
@app.get("/review", response_model=list[ReviewItem], summary="Items waiting for a person")
def review_list(status: str | None = "pending", doc_id: str | None = None, kind: str | None = None):
    return QUEUE.list(status, doc_id, kind)


@app.post("/review/{item_id}", response_model=ReviewItem, summary="Approve, correct or reject an item")
def review_decide(item_id: int, d: Decision):
    try:
        return QUEUE.decide(item_id, d.status, d.reviewer, d.correction, d.notes)
    except KeyError:
        raise HTTPException(404, "no such review item")
    except ValueError as e:
        raise HTTPException(422, str(e))


@app.get("/review/stats")
def review_stats():
    return QUEUE.stats()
