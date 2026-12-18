"""
Parser for SEC HTML filings, including inline XBRL (iXBRL).

HTML has no page geometry, so the parser lays the document out on virtual pages: block
text flows as lines, and each table row becomes one line with its label on the left and
each numeric cell right-aligned in its own column, the same shape the PDF parser produces.
Statement extraction and citations therefore work unchanged.

Inline XBRL facts (ix:nonFraction) are collected with their concept, context, scale and
sign, so extracted values can be tied to the company's own XBRL tagging
(verification.xbrl).
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

from bs4 import BeautifulSoup, NavigableString, Tag

from ..models import BBox, Document, Line, Page

PAGE_BREAK = re.compile(r"page-break-(before|after)\s*:\s*always", re.I)
BLOCK = {"p", "div", "h1", "h2", "h3", "h4", "h5", "h6", "li", "br", "tr", "table", "hr"}
LINES_PER_PAGE = 60
COL_X = 360.0            # right edge of the first value column on the virtual page
COL_W = 90.0
CHAR_W = 5.0


def _text(el) -> str:
    return re.sub(r"\s+", " ", el.get_text(" ", strip=True)).strip()


def _row_cells(tr: Tag) -> list[str]:
    cells = []
    for td in tr.find_all(["td", "th"]):
        t = _text(td)
        if t in ("", "$", "%", ")"):
            if t == ")" and cells:
                cells[-1] += ")"
            continue
        if t.startswith(")") and cells:
            cells[-1] += ")"
            t = t[1:].strip()
            if not t:
                continue
        cells.append(t)
    return cells


def _layout_row(cells: list[str]) -> tuple[str, list]:
    """Label then values; values right-aligned on fixed column edges."""
    label, values = [], []
    for c in cells:
        if values or re.fullmatch(r"\(?\$?\s?[\d,]+(\.\d+)?\)?%?|—|–|-", c.replace(" ", "")):
            values.append(c.replace(" ", ""))
        else:
            label.append(c)
    text, boxes = "", []
    x = 20.0
    for w in " ".join(label).split():
        if text:
            text += " "
        s = len(text)
        text += w
        boxes.append((s, len(text), BBox(x0=x, y0=0, x1=x + CHAR_W * len(w), y1=10)))
        x += CHAR_W * (len(w) + 1)
    for j, v in enumerate(values):
        if text:
            text += " "
        s = len(text)
        text += v
        right = COL_X + j * COL_W
        boxes.append((s, len(text), BBox(x0=right - CHAR_W * len(v), y0=0, x1=right, y1=10)))
    return text, boxes


def _ix_contexts(soup) -> dict[str, str]:
    """Context id -> fiscal period label (the year of its end date or instant)."""
    out = {}
    for c in soup.find_all(re.compile(r"^xbrli:context$", re.I)):
        end = c.find(re.compile(r"^xbrli:(enddate|instant)$", re.I))
        if c.get("id") and end and re.match(r"\d{4}", end.get_text(strip=True)):
            out[c["id"]] = end.get_text(strip=True)[:4]
    return out


def _ix_facts(soup) -> list[dict]:
    contexts = _ix_contexts(soup)
    facts = []
    for f in soup.find_all(re.compile(r"^ix:nonfraction$", re.I)):
        raw = _text(f)
        try:
            v = float(raw.replace(",", "")) if raw not in ("", "-", "—") else 0.0
        except ValueError:
            continue
        scale = int(f.get("scale", "0") or 0)
        sign = -1 if f.get("sign") == "-" else 1
        facts.append({"name": f.get("name"), "context": f.get("contextref"), "period": contexts.get(f.get("contextref")),
                      "value": sign * v * 10 ** scale,
                      "unit": f.get("unitref"), "decimals": f.get("decimals"), "text": raw})
    return facts


def parse_html(path: str | Path, doc_id: str | None = None) -> Document:
    path = Path(path)
    data = path.read_bytes()
    soup = BeautifulSoup(data, "lxml")
    for t in soup(["script", "style", "head"]):
        t.decompose()
    for t in soup.find_all(re.compile(r"^ix:header$", re.I)):
        t.decompose()
    raw_lines: list[tuple[str, list | None, bool]] = []      # (text, boxes or None, page break before)

    def walk(el, pending_break=False):
        nonlocal raw_lines
        for ch in el.children:
            if isinstance(ch, NavigableString):
                continue
            if not isinstance(ch, Tag):
                continue
            style = ch.get("style", "") or ""
            brk = bool(PAGE_BREAK.search(style))
            if ch.name == "table":
                for tr in ch.find_all("tr"):
                    cells = _row_cells(tr)
                    if cells:
                        text, boxes = _layout_row(cells)
                        raw_lines.append((text, boxes, brk))
                        brk = False
                continue
            if ch.name in BLOCK and not ch.find(BLOCK - {"br"}):
                t = _text(ch)
                if t:
                    raw_lines.append((t, None, brk))
                elif brk:
                    raw_lines.append(("", None, True))
                continue
            if brk:
                raw_lines.append(("", None, True))
            walk(ch)

    walk(soup.body or soup)
    pages, cur = [], []
    for text, boxes, brk in raw_lines:
        if (brk and cur) or len(cur) >= LINES_PER_PAGE:
            pages.append(cur)
            cur = []
        if text:
            cur.append((text, boxes))
    if cur:
        pages.append(cur)
    out_pages = []
    for i, items in enumerate(pages, 1):
        lines, chunks, off = [], [], 0
        for j, (text, boxes) in enumerate(items):
            y = 40 + j * 12.0
            if boxes is None:
                boxes, x = [], 20.0
                for m in re.finditer(r"\S+", text):
                    boxes.append((m.start(), m.end(), BBox(x0=x, y0=0, x1=x + CHAR_W * len(m.group(0)), y1=10)))
                    x += CHAR_W * (len(m.group(0)) + 1)
            boxes = [(s, e, BBox(x0=b.x0, y0=y, x1=b.x1, y1=y + 10)) for s, e, b in boxes]
            bb = BBox(x0=min(b.x0 for _, _, b in boxes), y0=y, x1=max(b.x1 for _, _, b in boxes), y1=y + 10)
            lines.append(Line(id=f"p{i}-l{j}", text=text, start=off, end=off + len(text), bbox=bb, word_boxes=boxes))
            chunks.append(text)
            off += len(text) + 1
        out_pages.append(Page(number=i, width=612, height=40 + 12 * max(len(items), 1) + 40, text="\n".join(chunks), lines=lines))
    return Document(id=doc_id or path.stem, name=path.name, source_path=str(path), sha256=hashlib.sha256(data).hexdigest(),
                    pages=out_pages, xbrl_facts=_ix_facts(BeautifulSoup(data, "lxml")))
