from fdd.models import Citation
from fdd.verification.citations import verify_citation
from fdd.verification.grounding import is_hallucination, verify_answer


def _row(a, concept, period):
    v = a.index[(concept, period)]
    ln = a.doc.line(v.citation.line_id)
    return Citation(doc_id=a.doc.id, page=v.citation.page, line_id=ln.id, start=ln.start, end=ln.end, quote=ln.text)


def test_citation_exact_and_fabricated(example):
    c = _row(example, "revenue", "2024")
    assert verify_citation(example.doc, c).ok
    fake = c.model_copy(update={"quote": c.quote.replace("1,100", "1,200")})
    assert not verify_citation(example.doc, fake).ok
    assert not verify_citation(example.doc, c.model_copy(update={"page": 999})).ok


def test_grounded_claims_pass(example):
    c = _row(example, "revenue", "2024")
    for claim in ["Net sales were $1.1 billion in 2024.", "Net sales were $1,100 million in 2024.",
                  "Net sales rose 10% from 2023 to 2024."]:
        assert not is_hallucination(verify_answer(example.doc, claim, [c], example.index)), claim


def test_hallucinations_are_caught(example):
    c = _row(example, "revenue", "2024")
    cases = {"Net sales were $1.3 billion in 2024.": "contradicted",
             "Net sales fell 10% from 2023 to 2024.": "unsupported",
             "Net sales rose 14% from 2023 to 2024.": "unsupported",
             "Net sales were $1,100 million in 2019.": "unsupported"}
    for claim, status in cases.items():
        v = verify_answer(example.doc, claim, [c], example.index)[0]
        assert v.status == status, (claim, v)
    assert is_hallucination(verify_answer(example.doc, "Net sales were $1,100 million.", [], example.index))
