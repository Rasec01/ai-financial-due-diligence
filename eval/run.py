"""
Run every evaluation and write eval/results.md and eval/results.json.

    python -m eval.run                 # all filings in data/annotations with a downloaded PDF
    python -m eval.run --quick         # skip FinanceBench and fault injection
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import yaml

from fdd.analysis.covenants import extract_covenants
from fdd.pipeline import analyse, load_document
from fdd.retrieval.index import VectorIndex

from .extraction import score as score_extraction
from .faults import score_contradictions, score_hallucination
from .qa import score_financebench, score_gold

ROOT = Path(__file__).resolve().parents[1]


def _pct(x):
    return f"{x:.1%}"


def covenant_scores(doc, gold):
    pred = {(c.metric, c.direction): c for c in extract_covenants(doc)}
    g = {(c["metric"], c["direction"]): c for c in gold}
    tp = sum(1 for k, c in pred.items() if k in g and g[k]["threshold"] == c.threshold)
    comp_ok = sum(1 for k, c in pred.items() if k in g and g[k].get("in_compliance_stated") == c.in_compliance_stated)
    return {"tp": tp, "fp": len(pred) - tp, "fn": len(g) - tp, "compliance_ok": comp_ok, "gold": len(g)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--quick", action="store_true")
    a = ap.parse_args()
    t0 = time.time()
    golds = [yaml.safe_load(open(f, encoding="utf-8")) for f in sorted((ROOT / "data/annotations").glob("*.yaml"))]
    golds = [g for g in golds if (ROOT / f"data/filings/{g['doc_id']}.pdf").exists()]
    fb_path = ROOT / "data/financebench_subset.json"
    fb = json.loads(fb_path.read_text(encoding="utf-8")) if fb_path.exists() else []
    R = {"docs": {}, "splits": {}}
    analyses = {}
    for g in golds:
        doc = load_document(ROOT / f"data/filings/{g['doc_id']}.pdf")
        an = analyse(doc)
        analyses[g["doc_id"]] = (an, g)
        ex = score_extraction(doc, an.values, g)
        cov = covenant_scores(doc, g["covenants"])
        qa = score_gold(an, g["questions"])
        checks = {s: sum(c.status.value == s for c in an.checks) for s in ("pass", "fail", "skipped")}
        R["docs"][g["doc_id"]] = {"split": g["split"], "extraction": {k: getattr(ex, k) for k in
                                  ("correct", "wrong", "missed", "spurious", "page_ok", "citation_ok", "gold", "extracted")},
                                  "extraction_errors": ex.errors, "covenants": cov, "qa": {k: v for k, v in qa.items() if k != "items"},
                                  "qa_items": qa["items"], "checks": checks,
                                  "failed_checks": [f"{c.name} ({c.period}): {c.difference:,.0f}" for c in an.checks if c.status.value == "fail"]}
    for split in ("dev", "test"):
        ds = [d for d in R["docs"].values() if d["split"] == split]
        if not ds:
            continue
        s = lambda k, sec="extraction": sum(d[sec][k] for d in ds)  # noqa: E731
        c, w, m, sp = s("correct"), s("wrong"), s("missed"), s("spurious")
        R["splits"][split] = {
            "filings": len(ds), "gold_values": c + w + m, "precision": c / max(c + w + sp, 1), "recall": c / max(c + w + m, 1),
            "wrong_values": w, "spurious": sp, "page_accuracy": s("page_ok") / max(c, 1), "citations_verified": s("citation_ok") / max(c, 1),
            "qa_n": s("n", "qa"), "qa_correct": s("correct", "qa"), "qa_wrong": s("wrong", "qa"), "qa_abstain": s("abstain", "qa"),
            "qa_verified": s("verified", "qa"),
            "cov_tp": s("tp", "covenants"), "cov_fp": s("fp", "covenants"), "cov_fn": s("fn", "covenants"),
            "cov_compliance_ok": s("compliance_ok", "covenants"),
            "checks_pass": s("pass", "checks"), "checks_fail": s("fail", "checks"), "checks_skipped": s("skipped", "checks"),
        }
    first = ROOT / "eval/test_first_run.log"
    if first.exists():
        last = [ln for ln in first.read_text(encoding="utf-8").splitlines() if ln.startswith("TOTAL")]
        R["test_first_run"] = last[-1] if last else None
    if not a.quick:
        if fb:
            per = []
            for it in fb:
                if it["doc_id"] in analyses:
                    per.append(it)
            fbres = {"n": 0, "page_hit": 0, "numeric": 0, "numeric_match": 0, "items": []}
            for did in sorted({it["doc_id"] for it in per}):
                an = analyses[did][0]
                r = score_financebench(an, VectorIndex(an.doc), [it for it in per if it["doc_id"] == did])
                for k in ("n", "page_hit", "numeric", "numeric_match"):
                    fbres[k] += r[k]
                fbres["items"] += r["items"]
            R["financebench"] = fbres
        R["hallucination"] = score_hallucination([(an, g["questions"]) for an, g in analyses.values()])
        R["contradictions"] = score_contradictions([an for an, _ in analyses.values()])
    R["seconds"] = round(time.time() - t0, 1)
    (ROOT / "eval/results.json").write_text(json.dumps(R, indent=1, default=str), encoding="utf-8")
    (ROOT / "eval/results.md").write_text(render(R, golds), encoding="utf-8")
    print((ROOT / "eval/results.md").read_text(encoding="utf-8"))


def render(R, golds) -> str:
    drafts = sum(1 for g in golds if not g["annotation"].get("reviewed_by"))
    L = ["# Evaluation results", "",
         f"Generated by `python -m eval.run` in {R['seconds']} s.", ""]
    if drafts:
        L += [f"> **Draft gold set:** {drafts} of {len(golds)} annotation files have not yet been checked by a person "
              "(see `data/annotations/ANNOTATION_GUIDELINES.md`). Treat these figures as provisional until they are.", ""]
    L += ["## Financial statement extraction", "",
          "| | Development (6 filings) | Held-out test (3 filings) |", "|---|---|---|"]
    d, t = R["splits"].get("dev", {}), R["splits"].get("test", {})
    for name, key, f in [("Gold values", "gold_values", str), ("Precision", "precision", _pct), ("Recall", "recall", _pct),
                         ("Wrong values (wrong number for a concept)", "wrong_values", str),
                         ("Spurious values (concept not presented on one line)", "spurious", str),
                         ("Cited page = gold page", "page_accuracy", _pct), ("Citations re-verified against the page", "citations_verified", _pct)]:
        L.append(f"| {name} | {f(d.get(key, 0)) if d else ''} | {f(t.get(key, 0)) if t else ''} |")
    if R.get("test_first_run"):
        L += ["", f"First run on the held-out filings, before any change prompted by them: `{R['test_first_run']}`. "
              "The extractor was then fixed for general causes (an index banner on every page, an untitled continuation "
              "page, per-share labels that only say 'per share' in their section heading, unseen label wording); the "
              "test figures above are after those fixes, so the held-out set is no longer untouched."]
    L += ["", "## Accounting identity checks on extracted statements", "",
          "| | Development | Test |", "|---|---|---|",
          f"| Passed | {d.get('checks_pass', '')} | {t.get('checks_pass', '')} |",
          f"| Failed | {d.get('checks_fail', '')} | {t.get('checks_fail', '')} |",
          f"| Skipped (not comparable, e.g. restricted cash) | {d.get('checks_skipped', '')} | {t.get('checks_skipped', '')} |", ""]
    for did, x in R["docs"].items():
        for fc in x["failed_checks"]:
            L.append(f"- {did}: {fc} (sent to review; see the filing's own disclosure)")
    L += ["", "## Question answering on gold questions", "",
          "Structured answers only: the number is computed from cited statement cells. A correct answer is within 0.5% "
          "(0.1 percentage points for percentages).", "",
          "| | Development | Test |", "|---|---|---|"]
    for name, key in [("Questions", "qa_n"), ("Correct", "qa_correct"), ("Wrong", "qa_wrong"), ("Abstained", "qa_abstain"),
                      ("Answered and verified", "qa_verified")]:
        L.append(f"| {name} | {d.get(key, '')} | {t.get(key, '')} |")
    L += ["", "## Covenant extraction", "",
          "A covenant counts as correct when metric, direction and threshold (or the absence of one) all match.", "",
          "| | Development | Test |", "|---|---|---|",
          f"| Correct | {d.get('cov_tp', '')} | {t.get('cov_tp', '')} |",
          f"| False positives | {d.get('cov_fp', '')} | {t.get('cov_fp', '')} |",
          f"| Missed | {d.get('cov_fn', '')} | {t.get('cov_fn', '')} |",
          f"| Compliance statement correct | {d.get('cov_compliance_ok', '')} | {t.get('cov_compliance_ok', '')} |", "",
          "The covenant extractor was written after reading these filings' covenant language, so these are development figures."]
    if "financebench" in R:
        fb = R["financebench"]
        L += ["", "## FinanceBench questions on the same filings", "",
              f"{fb['n']} expert-written questions (Islam et al., 2023) about these filings.", "",
              f"- Retrieval: an evidence page is among the top 5 retrieved pages for {fb['page_hit']} of {fb['n']} questions "
              f"({fb['page_hit'] / max(fb['n'], 1):.0%}). Text retrieval alone (TF-IDF + BM25) found 12; routing questions about "
              "financial concepts to the statement pages that hold them added the rest. Those routing hints were written after "
              "seeing these questions, so this is a development figure.",
              f"- Numeric answers: {fb['numeric']} questions have a number in the expert answer and a structured answer from the "
              f"system; the system's number matches the expert's in {fb['numeric_match']}.",
              "- The two mismatches are definitional: inventory turnover on average inventory (the expert used year-end "
              "inventory for AES but average for J&J), and the quick ratio as (current assets - inventories) / current "
              "liabilities (the expert excluded other current assets).",
              "- The rest are qualitative or multi-step questions (\"Is 3M capital-intensive?\"). Without an LLM, the system "
              "returns a cited passage for them and sends them to review rather than generating an answer."]
    if "hallucination" in R:
        h = R["hallucination"]
        L += ["", "## Hallucination detection (fault injection)", "",
              "Genuine claims built from correct extractions, and corrupted copies of each. The verifier uses no model.", "",
              "| Claim type | Flagged | Of | Rate |", "|---|---|---|---|",
              f"| Genuine (should pass) | {h['genuine_flagged']} | {h['genuine_n']} | {h['false_positive_rate']:.1%} false positives |"]
        for k, v in h["by_kind"].items():
            L.append(f"| Corrupted: {k} | {v['detected']} | {v['n']} | {v['rate']:.1%} |")
        L.append(f"| **All corrupted** | {h['detected']} | {h['corrupted_n']} | **{h['recall']:.1%} recall, {h['precision']:.1%} precision** |")
    if "contradictions" in R:
        c = R["contradictions"]
        L += ["", "## Contradiction detection", "",
              f"- Real filings: {c['tied_claims']} company-level MD&A claims tie out to the statements; "
              f"{c['real_contradictions_flagged']} contradictions flagged (none expected in audited filings).",
              f"- Fault injection: each tied claim was edited (amount, percentage or direction) in a copy of the filing.", "",
              "| Edit | Detected | Of | Rate |", "|---|---|---|---|"]
        for k, v in c["by_kind"].items():
            L.append(f"| {k} | {v['detected']} | {v['n']} | {v['rate']:.0%} |")
        L.append(f"| **All** | {c['detected']} | {c['injected']} | **{c['recall']:.0%}** |")
    return "\n".join(L) + "\n"


if __name__ == "__main__":
    main()
