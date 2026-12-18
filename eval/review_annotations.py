"""
Human review of gold annotations.

Draft annotations (written by an AI assistant from the page text) become `verified` only
after a person checks each value against the filing. For every draft value this tool shows
the statement line that contains it and asks for a decision:

    y  correct             n  wrong (you type the right value)
    s  skip for now        q  quit (progress is saved after every answer)

Some concepts are stored with a fixed sign whatever the filing prints (capex and costs positive,
tax expense positive); the prompt shows the rule for those.

    python -m eval.review_annotations data/annotations/3M_2022_10K.yaml --reviewer "César González"
    python -m eval.review_annotations data/annotations/3M_2022_10K.yaml --sheet review_3M.html
    python -m eval.review_annotations data/annotations/3M_2022_10K.yaml --reopen capex:2022 --reviewer "César González"

The --sheet option writes an HTML page with every value next to a highlighted image of its
source row, for reviewing at a glance before confirming in the terminal.
"""
from __future__ import annotations

import argparse
import base64
import html
from datetime import date
from pathlib import Path

import pymupdf
import yaml

from fdd.parsing.numbers import parse_cell
from fdd.pipeline import load_document

ROOT = Path(__file__).resolve().parents[1]

# concepts stored positive whatever sign the filing prints (ANNOTATION_GUIDELINES.md)
POSITIVE = {"cost_of_revenue", "sga", "rnd", "interest_expense", "capex"}
SIGN_RULES = {**{c: "stored as a positive number, whatever sign the filing prints" for c in POSITIVE},
              "income_tax": "stored as expense positive, benefit negative, whatever sign the filing prints",
              "operating_income": "a loss from operations is negative"}


def _hits(doc, page: int, reported: float):
    out = []
    for ln in doc.page(page).lines:
        for s, e, b in ln.word_boxes:
            v = parse_cell(ln.text[s:e])
            if v is not None and abs(abs(v) - abs(reported)) < 1e-9:
                out.append((ln, b))
    return out


def find_line(doc, page: int, reported: float, g: dict | None = None, v: dict | None = None):
    """
    Statement lines on the page that print this number (as a cell), best first.

    A number often appears on several rows (EPS from continuing operations and EPS on net income can both
    be (0.82)), so with the annotation file the row that also prints the same concept's other periods
    wins, and on that row the cell in this period's column.
    """
    hits = _hits(doc, page, reported)
    if not hits or g is None or v is None or len(hits) == 1:
        return hits
    sib = sorted((x for x in g["values"] if x["concept"] == v["concept"] and x["page"] == page),
                 key=lambda x: x["period"], reverse=True)
    def score(h):
        ln = h[0]
        cells = [parse_cell(ln.text[s:e]) for s, e, _ in ln.word_boxes]
        return sum(any(c is not None and abs(abs(c) - abs(x["reported"])) < 1e-9 for c in cells) for x in sib)
    best = max(score(h) for h in hits)
    on_line = [h for h in hits if score(h) == best]
    line = on_line[0][0]
    same = [h for h in on_line if h[0] is line]
    if len(same) > 1:
        # the same number twice on one row: take the cell in this period's column (periods run left to right, latest first)
        rank = [x["period"] for x in sib].index(v["period"]) if v in sib else 0
        nums = sorted((b for s, e, b in line.word_boxes if parse_cell(line.text[s:e]) is not None), key=lambda b: b.x0)
        target = nums[rank] if rank < len(nums) else None
        same = sorted(same, key=lambda h: h[1] is not target)
    return same + [h for h in hits if h not in same]


def sheet(g: dict, doc, out: Path):
    pdf = pymupdf.open(doc.source_path)
    rows = []
    for v in g["values"]:
        hits = find_line(doc, v["page"], v["reported"], g, v)
        img = ""
        if hits:
            ln, b = hits[0]
            clip = pymupdf.Rect(0, ln.bbox.y0 - 4, pdf[v["page"] - 1].rect.width, ln.bbox.y1 + 4)
            page = pdf[v["page"] - 1]
            annot = page.add_highlight_annot(pymupdf.Rect(b.x0, b.y0, b.x1, b.y1))
            pix = page.get_pixmap(matrix=pymupdf.Matrix(2, 2), clip=clip)
            page.delete_annot(annot)        # one highlight per row: do not carry it into the next image of this page
            img = f'<img src="data:image/png;base64,{base64.b64encode(pix.tobytes("png")).decode()}">'
        rows.append(f"<tr><td>{v['concept']}</td><td>{v['period']}</td><td>{v['reported']:,g}</td><td>p.{v['page']}</td>"
                    f"<td>{v['status']}</td><td>{img or '<i>number not found on page</i>'}</td></tr>")
    out.write_text("<!DOCTYPE html><meta charset='utf-8'><style>body{font-family:sans-serif;font-size:13px}td{border-bottom:1px solid #eee;"
                   "padding:4px 8px;vertical-align:middle}img{max-width:780px}</style>"
                   f"<h2>{html.escape(g['doc_id'])}: gold values for review</h2><table>{''.join(rows)}</table>", encoding="utf-8")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("annotation")
    ap.add_argument("--reviewer")
    ap.add_argument("--sheet", help="write an HTML review sheet instead of reviewing interactively")
    ap.add_argument("--reopen", nargs="+", metavar="CONCEPT:PERIOD",
                    help="put answered values back in the queue, undoing any correction (e.g. income_tax:2022)")
    a = ap.parse_args()
    path = Path(a.annotation)
    g = yaml.safe_load(path.read_text(encoding="utf-8"))
    doc = load_document(ROOT / f"data/filings/{g['doc_id']}.pdf")
    if a.sheet:
        sheet(g, doc, Path(a.sheet))
        print(f"wrote {a.sheet}")
        return
    if a.reopen:
        for key in a.reopen:
            concept, _, period = key.partition(":")
            found = [v for v in g["values"] if v["concept"] == concept and str(v["period"]) == period]
            if not found:
                print(f"{key}: no such value in {path.name} (it may have been dropped when the file was completed)")
            for v in found:
                if "corrected_from" in v:
                    v["reported"] = v.pop("corrected_from")
                v["status"] = "draft"
                print(f"{key}: reopened ({v['reported']:,g})")
        g["annotation"].pop("reviewed_by", None)
        g["annotation"].pop("reviewed_on", None)
        path.write_text(yaml.safe_dump(g, sort_keys=False, width=140, allow_unicode=True), encoding="utf-8")
        if not a.reviewer:
            return
    if not a.reviewer:
        ap.error("--reviewer is required for an interactive review")
    changed = 0

    def save():
        if all(v["status"] in ("verified", "rejected") for v in g["values"]):
            g["annotation"]["reviewed_by"] = a.reviewer
            g["annotation"]["reviewed_on"] = str(date.today())
            g["values"] = [v for v in g["values"] if v["status"] != "rejected"]
        tmp = path.with_suffix(".tmp")
        tmp.write_text(yaml.safe_dump(g, sort_keys=False, width=140, allow_unicode=True), encoding="utf-8")
        tmp.replace(path)

    todo = [v for v in g["values"] if v["status"] not in ("verified", "rejected")]
    print(f"{len(todo)} values to review in {path.name}; progress is saved after every answer.")
    try:
        for i, v in enumerate(todo, 1):
            hits = find_line(doc, v["page"], v["reported"], g, v)
            src = hits[0][0].text if hits else "(this number does not appear on the page — check the page number)"
            rule = SIGN_RULES.get(v["concept"])
            print(f"\n[{i}/{len(todo)}] {v['concept']} {v['period']} = {v['reported']:,g}   [{g['doc_id']} p.{v['page']}]"
                  f"\n  source: {src}" + (f"\n  rule:   {rule}" if rule else ""))
            ans = ""
            while ans not in ("y", "n", "s", "q"):
                ans = input("  correct? [y/n/s/q] ").strip().lower()
            if ans == "q":
                break
            if ans == "s":
                continue
            if ans == "y":
                v["status"] = "verified"
            else:
                while True:
                    new = input("  correct value, as printed or with the sign rule applied (blank to drop it): ").strip()
                    if not new:
                        v["corrected_from"], v["status"] = v["reported"], "rejected"
                        break
                    val = parse_cell(new.replace("$", "").strip())
                    if val is None:
                        print("  not a number; type it like 1,749 or (1,749) or -1749")
                        continue
                    if v["concept"] in POSITIVE:
                        val = abs(val)
                    elif v["concept"] == "income_tax" and val < 0 and rule:
                        print("  note: income tax is stored as expense positive, benefit negative")
                    v["corrected_from"], v["reported"], v["status"] = v["reported"], val, "verified"
                    break
            changed += 1
            save()
    except (KeyboardInterrupt, EOFError):
        print("\ninterrupted")
    save()
    print(f"\n{changed} values updated; file status: {'verified' if g['annotation'].get('reviewed_by') else 'draft'}")


if __name__ == "__main__":
    main()
