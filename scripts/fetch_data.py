"""
Download the filings and FinanceBench questions used by the evaluation.

The PDFs are SEC filings redistributed by the FinanceBench project
(https://github.com/patronus-ai/financebench, Islam et al., 2023). They are not stored in
this repository; this script fetches them and checks each against the SHA-256 recorded in
its annotation file, so the gold labels always refer to the exact same bytes.

    python scripts/fetch_data.py
"""
from __future__ import annotations

import hashlib
import json
import sys
import urllib.request
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
BASE = "https://raw.githubusercontent.com/patronus-ai/financebench/main"


def fetch(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "ai-financial-due-diligence"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return r.read()


def main():
    out = ROOT / "data/filings"
    out.mkdir(parents=True, exist_ok=True)
    ok = True
    docs = []
    for f in sorted((ROOT / "data/annotations").glob("*.yaml")):
        g = yaml.safe_load(f.read_text(encoding="utf-8"))
        docs.append(g["doc_id"])
        dest = out / f"{g['doc_id']}.pdf"
        if not dest.exists():
            print(f"downloading {g['doc_id']}.pdf")
            dest.write_bytes(fetch(f"{BASE}/pdfs/{g['doc_id']}.pdf"))
        sha = hashlib.sha256(dest.read_bytes()).hexdigest()
        if sha != g["sha256"]:
            print(f"  checksum mismatch for {dest.name}: annotations refer to a different file", file=sys.stderr)
            ok = False
    rows = [json.loads(ln) for ln in fetch(f"{BASE}/data/financebench_open_source.jsonl").decode().splitlines() if ln.strip()]
    subset = [{"financebench_id": r["financebench_id"], "doc_id": r["doc_name"], "question": r["question"], "answer": r["answer"],
               "question_type": r["question_type"], "question_reasoning": r.get("question_reasoning"),
               "evidence_pages": sorted({e["evidence_page_num"] + 1 for e in r["evidence"]})}   # FinanceBench pages are 0-based
              for r in rows if r["doc_name"] in docs]
    (ROOT / "data/financebench_subset.json").write_text(json.dumps(subset, indent=1), encoding="utf-8")
    print(f"{len(docs)} filings, {len(subset)} FinanceBench questions")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
