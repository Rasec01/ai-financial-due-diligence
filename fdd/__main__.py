"""
Command line.

    python -m fdd analyse data/filings/3M_2022_10K.pdf --report outputs/3M.html
    python -m fdd ask data/filings/3M_2022_10K.pdf "What was the gross margin in 2022?"
    python -m fdd verify data/filings/3M_2022_10K.pdf "Net sales were $36.9 billion in 2022." --page 48
    python -m fdd review                       # list pending review items
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from .diligence import run_diligence
from .models import Citation
from .pipeline import analyse, load_document
from .qa.answer import ask
from .report.html import render_report
from .review.queue import ReviewQueue
from .verification.grounding import verify_answer


def main():
    ap = argparse.ArgumentParser(prog="fdd", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    a1 = sub.add_parser("analyse", help="extract, check and analyse a filing")
    a1.add_argument("filing")
    a1.add_argument("--report", help="write the source-linked HTML report here")
    a1.add_argument("--json", help="write the extracted values and findings as JSON here")
    a2 = sub.add_parser("ask", help="ask a question about a filing")
    a2.add_argument("filing")
    a2.add_argument("question")
    a2.add_argument("--mode", default="auto", choices=["auto", "structured", "extractive", "llm"])
    a3 = sub.add_parser("verify", help="check a free-text answer against a filing")
    a3.add_argument("filing")
    a3.add_argument("answer")
    a3.add_argument("--page", type=int, action="append", help="cite this whole page (repeatable)")
    a4 = sub.add_parser("review", help="list review items")
    a4.add_argument("--db", default="review.db")
    a4.add_argument("--status", default="pending")
    args = ap.parse_args()

    if args.cmd == "review":
        for it in ReviewQueue(args.db).list(args.status):
            print(f"#{it.id} [{it.kind}] {it.doc_id}: {it.reason}")
        return
    an = analyse(load_document(args.filing))
    if args.cmd == "analyse":
        d = run_diligence(an, ReviewQueue())
        print(json.dumps(d.summary(), indent=1))
        for f in d.findings:
            if f.needs_review:
                print(f"  [{f.severity}] {f.title}")
        if args.report:
            Path(args.report).parent.mkdir(parents=True, exist_ok=True)
            Path(args.report).write_text(render_report(d), encoding="utf-8")
            print(f"report: {args.report}")
        if args.json:
            Path(args.json).write_text(json.dumps({"summary": d.summary(), "values": [v.model_dump(mode="json") for v in an.values],
                                                   "checks": [c.model_dump(mode="json") for c in an.checks],
                                                   "findings": [f.model_dump(mode="json") for f in d.findings],
                                                   "covenants": [c.model_dump(mode="json") for c in d.covenants]}, indent=1), encoding="utf-8")
    elif args.cmd == "ask":
        llm = None
        if args.mode in ("auto", "llm"):
            import os
            if os.environ.get("ANTHROPIC_API_KEY"):
                from .qa.answer import LLMClient
                llm = LLMClient()
        r = ask(args.question, an, mode=args.mode, llm=llm, review_queue=ReviewQueue())
        print(f"{r.answer}\n  method={r.method} verified={r.verified} confidence={r.confidence:.2f}")
        if r.calculation:
            print(f"  calculation: {r.calculation}")
        for c in r.evidence[:5]:
            print(f"  source: page {c.page}: {c.quote[:100]!r}")
        if r.review_id:
            print(f"  sent to review as #{r.review_id}")
    elif args.cmd == "verify":
        cits = [Citation(doc_id=an.doc.id, page=p, start=0, end=len(an.doc.page(p).text), quote=an.doc.page(p).text)
                for p in (args.page or [])]
        for v in verify_answer(an.doc, args.answer, cits, an.index):
            print(f"[{v.status}] {v.claim}")
            for r in v.reasons:
                print(f"    - {r}")


if __name__ == "__main__":
    main()
