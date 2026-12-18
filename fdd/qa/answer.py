"""
Question answering with verification and human review.

Order of preference:
1. structured  - computed from cited statement cells (exact and reproducible)
2. llm         - an LLM reads retrieved chunks and must cite chunk IDs; every claim is then
                 checked by verification.grounding, independently of the model
3. extractive  - the best-matching retrieved sentence, quoted verbatim

Anything not fully verified, or below the confidence threshold, is queued for review.
"""
from __future__ import annotations

import json
import os
import re

from ..models import Answer, Citation, Claim
from ..pipeline import Analysis
from ..retrieval.index import VectorIndex, tokens
from ..verification.citations import verify_citation
from ..verification.grounding import is_hallucination, split_claims, verify_answer
from .structured import answer_structured, statement_pages_for

REVIEW_THRESHOLD = 0.8
# "why" questions need a passage; "has X improved? ... explain" is answered by the computed comparison
NARRATIVE = re.compile(r"^\s*(why|how come|what (drove|drives|caused|explains|were the (drivers|reasons)))|"
                       r"\bwhat (drove|caused)\b|\b(drivers? of|reasons? for)\b", re.I)

LLM_PROMPT = """You are a financial analyst answering a question about a company filing.
Use only the numbered excerpts below. Every sentence of your answer must cite the excerpt(s)
it relies on, and you must not state any number that is not in a cited excerpt or computed
from cited numbers. If the excerpts do not answer the question, say so.

Question: {question}

Excerpts:
{excerpts}

Reply with JSON only:
{{"answer": "...", "claims": [{{"text": "one sentence of the answer", "excerpts": [1, 2]}}]}}"""


class LLMClient:
    """Minimal Anthropic client; any object with .complete(prompt) -> str can be used instead."""
    def __init__(self, model: str | None = None):
        import anthropic
        self.client = anthropic.Anthropic()
        self.model = model or os.environ.get("FDD_LLM_MODEL", "claude-sonnet-4-5")

    def complete(self, prompt: str) -> str:
        msg = self.client.messages.create(model=self.model, max_tokens=800, messages=[{"role": "user", "content": prompt}])
        return "".join(b.text for b in msg.content if getattr(b, "type", "") == "text")


def _extractive(question: str, index: VectorIndex, k: int = 5) -> Answer:
    hits = index.search(question, k=k)
    qt = set(tokens(question))
    best, best_score, best_cit = None, -1.0, None
    for chunk, score in hits:
        page = index.doc.page(chunk.page)
        for ln in page.lines:
            if ln.start < chunk.start or ln.end > chunk.end:
                continue
            overlap = len(qt & set(tokens(ln.text))) / (len(qt) or 1)
            s = overlap + score * 10 + (0.1 if re.search(r"\d", ln.text) else 0)
            if s > best_score:
                best, best_score = ln, s
                best_cit = Citation(doc_id=chunk.doc_id, page=chunk.page, line_id=ln.id, start=ln.start, end=ln.end,
                                    quote=ln.text)
    if not best:
        return Answer(question=question, answer="No relevant passage found.", method="abstain")
    return Answer(question=question, answer=best.text, method="extractive", claims=[Claim(text=best.text, citations=[best_cit])],
                  evidence=[c.citation() for c, _ in hits], confidence=min(0.6, best_score / 2))


def _llm(question: str, index: VectorIndex, llm, k: int = 6) -> Answer:
    hits = index.search(question, k=k)
    excerpts = "\n\n".join(f"[{i + 1}] (page {c.page}) {c.text}" for i, (c, _) in enumerate(hits))
    raw = llm.complete(LLM_PROMPT.format(question=question, excerpts=excerpts))
    m = re.search(r"\{.*\}", raw, re.S)
    try:
        data = json.loads(m.group(0)) if m else {"answer": raw, "claims": []}
    except json.JSONDecodeError:
        data = {"answer": raw, "claims": []}
    claims = []
    for cl in data.get("claims") or [{"text": s, "excerpts": []} for s in split_claims(data.get("answer", ""))]:
        cits = [hits[i - 1][0].citation() for i in cl.get("excerpts", []) if isinstance(i, int) and 1 <= i <= len(hits)]
        claims.append(Claim(text=cl.get("text", ""), citations=cits))
    return Answer(question=question, answer=data.get("answer", ""), method="llm", claims=claims,
                  evidence=[c.citation() for c, _ in hits], confidence=0.7)


def retrieve_pages(question: str, analysis: Analysis, index: VectorIndex, k: int = 5) -> list[int]:
    """Statement pages for the concepts the question names, then pages found by text retrieval."""
    pages = statement_pages_for(question, analysis.index)[:2]
    for p, _, _ in index.search_pages(question, k=k + 2):
        if p not in pages:
            pages.append(p)
    return pages[:k]


def verify(answer: Answer, analysis: Analysis) -> Answer:
    """Attach claim verdicts and set `verified`; never trusts the producer of the answer."""
    doc, facts = analysis.doc, analysis.index
    if answer.method == "structured":
        cit_ok = all(verify_citation(doc, c).ok for c in answer.evidence)
        failing = [c for c in analysis.checks if c.status.value == "fail"
                   and any(e.page in {x.page for x in answer.evidence} for e in c.citations)]
        answer.verified = cit_ok and not failing
        if failing:
            answer.confidence = min(answer.confidence, 0.5)
            answer.calculation = (answer.calculation or "") + " | identity check failing on a cited statement: " + failing[0].name
        return answer
    if answer.method == "abstain":
        return answer
    verdicts = []
    for cl in answer.claims or [Claim(text=answer.answer, citations=answer.evidence[:1])]:
        verdicts += verify_answer(doc, cl.text, cl.citations, facts)
    answer.verdicts = verdicts
    answer.verified = bool(verdicts) and not is_hallucination(verdicts) and all(v.status == "supported" for v in verdicts)
    if is_hallucination(verdicts):
        answer.confidence = min(answer.confidence, 0.2)
    return answer


def ask(question: str, analysis: Analysis, index: VectorIndex | None = None, mode: str = "auto", llm=None,
        review_queue=None) -> Answer:
    ans = None
    narrative = bool(NARRATIVE.search(question))
    computed = answer_structured(question, analysis.index, analysis.periods) if mode in ("auto", "structured") else None
    if mode == "structured" or (computed and computed.method == "structured" and not narrative):
        ans = computed
    if ans is None and mode in ("auto", "llm") and llm is not None:
        index = index or VectorIndex(analysis.doc)
        ans = _llm(question, index, llm)
    if ans is None and mode in ("auto", "extractive", "llm"):
        index = index or VectorIndex(analysis.doc)
        ans = _extractive(question, index)
    if ans is None:
        ans = Answer(question=question, answer="Cannot answer.", method="abstain")
    if narrative and computed and computed.method == "structured" and ans.method != "structured":
        # a "why" question: give the verified figure alongside the passage that explains it
        ans.calculation = f"{computed.answer} ({computed.calculation})"
        ans.evidence = computed.evidence + ans.evidence
    ans = verify(ans, analysis)
    if review_queue is not None and (not ans.verified or ans.confidence < REVIEW_THRESHOLD):
        reason = ("unsupported or contradicted claim" if is_hallucination(ans.verdicts) else
                  "not verified" if not ans.verified else "low confidence")
        ans.review_id = review_queue.add(analysis.doc.id, "answer", reason, ans.model_dump(mode="json"))
    return ans
