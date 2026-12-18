# AI Financial Due Diligence

Reads company filings and pulls out the financially material information: the statements, debt covenants, what management says in MD&A, accounting red flags, and places where the filing contradicts itself. Every figure it reports is tied to an exact location in the source document.

**The point is verifiable accuracy, not the use of an LLM.** Every number in every output carries a citation (page, character span and word box) that is re-checked against the document. Arithmetic is done in Python, never generated. An LLM is optional, and its answers are treated as untrusted: each claim is checked against the filing by deterministic code before it is shown. Whatever cannot be verified goes to a human-review queue.

## Results

On nine 10-K filings (566 hand-annotated values, 97 gold questions, 38 FinanceBench questions). Full details are in [`eval/results.md`](eval/results.md).

| | Development set (6 filings) | Held-out test set (3 filings) |
|---|---|---|
| Statement extraction: precision / recall | 100% / 100% | 98.9% / 100% |
| Wrong number for a concept | 0 of 384 | 0 of 182 |
| Citations that re-verify against the page | 100% | 100% |
| Gold questions answered correctly / wrongly / abstained | 65 / 0 / 0 | 32 / 0 / 0 |
| Covenants (metric, direction, threshold) | 6 of 6, no false positives | 1 of 1, no false positives |

- **First run on the held-out filings, before any fixes:** 100% precision and 56% recall. The extractor missed things rather than guessing. Fixing the general causes (described in [`eval/results.md`](eval/results.md)) brought recall to 100%. The test set is therefore no longer untouched, and both numbers are reported.
- **Hallucination detection:** 97.2% of 178 deliberately corrupted claims are caught (wrong figure, wrong year, wrong page, fabricated quote), with 0 false positives on 45 genuine claims.
- **Contradiction detection:**
  - No false contradictions on the real filings, where 17 company-level MD&A claims tie out to the statements.
  - 83% of planted errors are caught: 100% of flipped directions, 94% of 10–15% amount changes, 90% of percentage changes.
  - 50% of 40–50% amount changes are caught. A change that large is indistinguishable from a segment figure unless something else in the sentence anchors it.
- **FinanceBench (expert questions on the same filings):**
  - An evidence page is among the top 5 retrieved pages for 61% of questions.
  - The system's number matches the expert's on 7 of 9 numeric questions. The other two differ by definition (inventory turnover on average inventory; quick ratio including other current assets).

> **How the gold set was made.** Claude, an AI assistant, made the first pass by reading the page text with a tool independent of this project's parser. César González then checked every value against the highlighted source row with `eval/review_annotations.py`, which records the reviewer and date in each annotation file. Sign conventions (for example, capex and costs stored as positive numbers) follow [`ANNOTATION_GUIDELINES.md`](data/annotations/ANNOTATION_GUIDELINES.md).

## How accuracy is made checkable

```
 PDF / HTML-iXBRL
       │  parsing: every word keeps its page, character offsets and box
       ▼
 Document ──► statement extraction ──► values, each with a Citation ──┐
       │          │                                                   │
       │          ├─ accounting identities (A = L + E, cash roll-forward, CF vs BS cash, GP = revenue − COGS)
       │          └─ XBRL tie-out (iXBRL filings): extracted value = the filer's own us-gaap tag
       │                                                              │
       ├─► retrieval (TF-IDF + BM25, statement routing) ─► QA ────────┤ structured: computed from cited cells
       │                                                              │ llm (optional): must cite excerpts
       │                                                              ▼
       │                                           verifier: citations exist and match; every number is in
       │                                           the cited text or one arithmetic step from it; years
       │                                           match; claims agree with the statements
       ├─► covenants ─► thresholds, compliance, approximate headroom
       ├─► MD&A ─► tone, stated drivers, company-level claims ─► contradiction check against the statements
       └─► anomaly screens ─► Beneish M-score, Sloan accruals, cash conversion, growth gaps, margin swings, Benford
                                                              │
                         anything unverified or flagged ──────┴──► human-review queue (SQLite) ──► gold set
```

| Guarantee | How it is enforced |
|---|---|
| Every figure has a source | `FinancialValue.citation`: page, character span, word box; `verify_value_citation` re-reads the span and parses it back to the number |
| No generated arithmetic | Ratios, growth rates and sums are computed in `qa/structured.py` from cited inputs; the formula and inputs are returned with the answer |
| Extraction errors surface | Accounting identities on every statement; XBRL tie-out when tags are available; a failing check lowers confidence and queues the values for review |
| LLM output is not trusted | `verification/grounding.py` checks each sentence. A number must appear in the cited text (allowing for scale words and rounding) or be derivable from at most two cited numbers. It must agree with the statements for the year it names. Its quotes must match the page, including every digit. |
| Unverified means reviewed | `review/queue.py`: unsupported answers, failing checks, low-confidence covenants and flagged findings wait for a person; corrections export to the gold format |

## Quick start

```bash
pip install -r requirements.txt
python scripts/fetch_data.py            # downloads the 9 filings (SEC 10-Ks via FinanceBench) and checks SHA-256

python -m fdd analyse data/filings/3M_2022_10K.pdf --report outputs/3M.html
python -m fdd ask data/filings/3M_2022_10K.pdf "What was 3M's gross margin in 2022?"
python -m fdd verify data/filings/3M_2022_10K.pdf "Net sales were \$36.9 billion in 2022." --page 48

uvicorn fdd.api.app:app --reload        # API docs at http://127.0.0.1:8000/docs
python -m eval.run                      # every metric above; writes eval/results.md
pytest -q
```

Set `ANTHROPIC_API_KEY` to enable LLM answers for questions the structured layer cannot answer. They are verified the same way.

### The report

`python -m fdd analyse ... --report` writes one self-contained HTML file. The statements, identity checks, ratios, anomaly screens, covenants, MD&A claims and contradictions appear on the left; the filing's pages appear on the right. Clicking any figure scrolls to its page and highlights the exact cell or sentence. A sample for 3M's 2022 10-K is in [`docs/sample_report_3M_2022.html`](docs/sample_report_3M_2022.html).

## API

| Method | Path | |
|---|---|---|
| POST | `/documents` | Upload a filing (PDF or HTML/iXBRL); runs the full pass |
| GET | `/documents/{id}/statements` | Canonical values with citations (filter by `concept`, `period`) |
| GET | `/documents/{id}/checks` | Accounting identities and XBRL tie-outs |
| GET | `/documents/{id}/anomalies` · `/covenants` · `/mdna` · `/contradictions` | Findings, each cited |
| POST | `/documents/{id}/ask` | Question answering (`structured`, `extractive`, `llm`, `auto`) with verdicts |
| POST | `/documents/{id}/verify` | Check any answer, from any source, against the filing |
| GET | `/documents/{id}/report` | Source-linked HTML report |
| GET / POST | `/review`, `/review/{item}` | List items; approve, correct or reject |

## Evaluation data

- **Filings.** Nine 10-Ks: 3M, Amcor, AMD, Best Buy, Boeing and PepsiCo (development); Johnson & Johnson, AES and CVS Health (held-out test). The PDFs are SEC filings as distributed by [FinanceBench](https://github.com/patronus-ai/financebench). They are downloaded by `scripts/fetch_data.py`, not stored here, and checked against the SHA-256 in each annotation file.
- **Gold annotations** (`data/annotations/*.yaml`). They contain 566 statement values (current and prior year, ~37 concepts), every financial maintenance covenant with its threshold and compliance statement, and 97 questions with answers computed from the gold values. Rules for ambiguous cases are in [`ANNOTATION_GUIDELINES.md`](data/annotations/ANNOTATION_GUIDELINES.md); for example, which line counts as SG&A, and the sign conventions for tax and capex. The held-out annotations were written before the extractor was run on those filings.
- **FinanceBench.** The 38 open-source questions about these filings (Islam et al., 2023, *FinanceBench: A New Benchmark for Financial Question Answering*) are scored separately, with their expert answers.
- **Fault injection** (`eval/faults.py`). The detectors are scored by planting known errors: corrupted claims for the verifier, and edited MD&A sentences for the contradiction check.

## Limitations

- Nine filings are a small sample. The PDF path has been evaluated on these layouts only. The HTML/iXBRL path is tested on a synthetic fixture, because SEC EDGAR was not reachable from the build environment.
- Scanned PDFs need OCR, which is not included.
- The contradiction check is deliberately conservative. It only scores MD&A claims it can tie to company-level figures. Segment, organic and adjusted claims are skipped, not checked.
- Covenant headroom is approximated from GAAP figures. Credit agreements define their own EBITDA and debt.
- Anomaly screens are screens. AMD's 2022 Beneish score is flagged because of the Xilinx acquisition, a known false-positive pattern; every flag goes to review with that caveat.
- MD&A tone uses a small built-in finance word list. Point `FDD_LM_DICTIONARY` at the Loughran-McDonald Master Dictionary CSV to use the full lexicon.
- Retrieval is lexical by default. `SentenceTransformerEmbedder` is ready for a local embedding model.

## Project structure

```
fdd/
├── models.py              Pydantic models: Document, Citation, FinancialValue, Finding, Covenant, Answer, ReviewItem
├── parsing/               pdf.py (PyMuPDF word boxes), html.py (HTML + inline XBRL), numbers.py
├── extraction/            statements.py (locate, read columns, map), taxonomy.py (concepts, label patterns, signs)
├── verification/          citations.py, identities.py, grounding.py (hallucination detection), xbrl.py
├── retrieval/index.py     chunking, TF-IDF / dense embedder, BM25, reciprocal-rank fusion
├── qa/                    structured.py (metrics from cited cells), answer.py (routing, LLM, verification, review)
├── analysis/              anomalies.py, covenants.py, mdna.py, contradictions.py, text.py
├── review/queue.py        SQLite review queue
├── report/html.py         source-linked report
├── api/app.py             FastAPI
├── diligence.py           the full pass
└── pipeline.py            parse, cache, extract, check
eval/                      extraction.py, qa.py, faults.py, run.py, review_annotations.py, results.md
data/annotations/          gold set and guidelines
scripts/fetch_data.py      downloads and checksums the filings
tests/                     unit, regression and API tests; synthetic iXBRL fixture
```

## License

MIT for the code. The filings are public SEC documents. Cite FinanceBench if you use its questions.
