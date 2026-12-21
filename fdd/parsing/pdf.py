"""
PDF parser built on PyMuPDF's word boxes.

Words are grouped into visual lines by vertical position (statement tables put the
label and the period columns on one line but often in different text blocks), and
each word keeps its box, so any span of a line can be cited and highlighted.
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

import pymupdf

from ..models import BBox, Document, Line, Page

FORM_RE = re.compile(r"(10-?K|10-?Q|8-?K|20-?F|40-?F|EARNINGS|ANNUALREPORT)", re.I)


def _group_lines(words, tol: float = 2.5):
    """Cluster words whose vertical centres are within `tol` points, top to bottom."""
    ws = sorted(words, key=lambda w: ((w[1] + w[3]) / 2, w[0]))
    lines: list[list] = []
    for w in ws:
        yc = (w[1] + w[3]) / 2
        if lines and abs(lines[-1][0] - yc) <= tol:
            lines[-1][1].append(w)
            n = len(lines[-1][1])
            lines[-1][0] = (lines[-1][0] * (n - 1) + yc) / n
        else:
            lines.append([yc, [w]])
    return [sorted(ws_, key=lambda w: w[0]) for _, ws_ in lines]


def _join_split_brackets(ws):
    """Join a lone ")" to the number before it: some filings print negatives as "(43,935 )"."""
    out = []
    for w in ws:
        if w[4] == ")" and out and out[-1][4].startswith("(") and not out[-1][4].endswith(")") \
                and w[0] - out[-1][2] < 6:
            p = out[-1]
            out[-1] = (p[0], min(p[1], w[1]), w[2], max(p[3], w[3]), p[4] + ")") + tuple(p[5:])
        else:
            out.append(w)
    return out


def parse_pdf(path: str | Path, doc_id: str | None = None) -> Document:
    path = Path(path)
    data = path.read_bytes()
    pdf = pymupdf.open(stream=data, filetype="pdf")
    pages = []
    for i, pg in enumerate(pdf, start=1):
        words = [w for w in pg.get_text("words") if w[4].strip()]
        lines, chunks, offset = [], [], 0
        for j, ws in enumerate(_group_lines(words)):
            ws = _join_split_brackets(ws)
            text, boxes = "", []
            for w in ws:
                if text:
                    text += " "
                s = len(text)
                text += w[4]
                boxes.append((s, len(text), BBox(x0=w[0], y0=w[1], x1=w[2], y1=w[3])))
            bb = BBox(x0=min(w[0] for w in ws), y0=min(w[1] for w in ws),
                      x1=max(w[2] for w in ws), y1=max(w[3] for w in ws))
            lines.append(Line(id=f"p{i}-l{j}", text=text, start=offset, end=offset + len(text),
                              bbox=bb, word_boxes=boxes))
            chunks.append(text)
            offset += len(text) + 1
        pages.append(Page(number=i, width=pg.rect.width, height=pg.rect.height, text="\n".join(chunks), lines=lines))
    stem = path.stem
    m = FORM_RE.search(stem)
    year = re.search(r"(19|20)\d{2}", stem)
    company = re.split(r"_(?:19|20)\d{2}", stem)[0].replace("_", " ").title() if "_" in stem else None
    return Document(id=doc_id or stem, name=path.name, company=company, form=re.sub(r"^(\d+)-?([A-Z])$", r"\1-\2", m.group(1).upper()) if m else None,
                    fiscal_year=int(year.group(0)) if year else None, source_path=str(path),
                    sha256=hashlib.sha256(data).hexdigest(), pages=pages)


def render_page_png(path: str | Path, page: int, zoom: float = 1.5) -> bytes:
    """PNG of one page, for the source viewer."""
    pdf = pymupdf.open(str(path))
    return pdf[page - 1].get_pixmap(matrix=pymupdf.Matrix(zoom, zoom)).tobytes("png")
