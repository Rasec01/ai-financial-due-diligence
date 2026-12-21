"""
Primary financial statement extraction.

1. Locate the income statement, balance sheet and cash-flow statement pages by their
   titles, rejecting indexes, comprehensive-income statements, guarantor schedules and notes.
2. Find the period columns from where the numbers sit (numbers are right-aligned, so their
   right edges cluster) and read the period labels from the header above.
3. Turn each line into a row: label on the left, one cell per column, every cell cited
   down to its word box on the page.
4. Map rows to canonical concepts (taxonomy.py) and apply the stated scale.
"""
from __future__ import annotations

import re
from collections import defaultdict

import numpy as np

from ..models import Citation, Document, FinancialValue, LineItem, Page, Statement, StatementType
from ..parsing.numbers import YEAR_RE, detect_scale, is_dash, parse_cell
from .taxonomy import CONCEPTS, normalise_label

TITLES = {
    StatementType.income: re.compile(
        r"^(consolidated |combined )?(statements?|statement) of (consolidated )?(income|operations|earnings)\b|"
        r"^(consolidated )?income statements?\b|^(consolidated )?statements? of (income|earnings|operations)", re.I),
    StatementType.balance: re.compile(
        r"^(consolidated |combined )?(balance sheets?|statements? of financial (position|condition))\b", re.I),
    StatementType.cash_flow: re.compile(r"^(consolidated |combined )?statements? of cash flows?\b|^(consolidated )?cash flows? statements?", re.I),
}
REJECT_HEAD = re.compile(r"deed of cross|guarantor|parent company|condensed|supplemental|"
                         r"selected financial|summarized|quarterly|unaudited|pro forma|segment", re.I)
COMPREHENSIVE = re.compile(r"comprehensive", re.I)
CONTINUES = re.compile(r"(\b(and|or|of|the|for|to|in|net of)|,|-)$", re.I)   # a label that runs on to the next line
SUMMARY_TITLE = re.compile(r"\b(data|highlights|summary)\b", re.I)   # MD&A tables titled like a statement
CONTINUED = re.compile(r"\(continued\)|continued", re.I)
DATE_HDR = re.compile(r"(january|february|march|april|may|june|july|august|september|october|november|december)", re.I)


# ---------------------------------------------------------------- locating statements
def _title_line(page: Page, kind: StatementType, max_lines: int = 7):
    for i, ln in enumerate(page.lines[:max_lines]):
        t = ln.text.strip()
        if len(t) > 110 or re.search(r"\b(were|was|are|is)\b|as follows|:$", t, re.I):
            continue                      # a sentence mentioning the statement, not its title
        t2 = re.sub(r"^.*?(?=(consolidated|combined|income statements?|cash flows? statements?|statements?|balance))", "", t,
                    count=1, flags=re.I)
        if TITLES[kind].search(t2):
            return i, t
    return None


def _numeric_lines(page: Page) -> int:
    return sum(1 for ln in page.lines if sum(parse_cell(t) is not None for t in ln.text.split()) >= 2)


def find_statement_pages(doc: Document) -> dict[StatementType, list[int]]:
    """Best primary page for each statement, plus continuation pages."""
    found = {}
    for kind in StatementType:
        best, best_score = None, -1e9
        for p in doc.pages:
            hit = _title_line(p, kind)
            if not hit:
                continue
            idx, title = hit
            head = " ".join(ln.text for ln in p.lines[:8])
            if REJECT_HEAD.search(head) or (kind == StatementType.income and COMPREHENSIVE.search(title)) \
                    or SUMMARY_TITLE.search(title):
                continue
            # an index page lists several statements; a statement page has one title
            if sum(1 for k in StatementType if _title_line(p, k, max_lines=40)) > 1 and _numeric_lines(p) < 15:
                continue
            n = _numeric_lines(p)
            if n < 8:
                continue
            score = n / 10 - idx + (3 if re.search(r"consolidated", title, re.I) else 0)
            if CONTINUED.search(title):
                score -= 5
            if score > best_score:
                best, best_score = p.number, score
        if best is None:
            continue
        pages = [best]
        nxt = best + 1
        first_years = _header_years(doc.page(best))
        while nxt <= len(doc.pages):
            p = doc.page(nxt)
            head = " ".join(ln.text for ln in p.lines[:6])
            titled_cont = TITLES[kind].search(re.sub(r"^.*?(?=(consolidated|income statements?|cash flows? statements?|statements?|balance))",
                                                     "", head, count=1, flags=re.I)) \
                and CONTINUED.search(head)
            # an untitled continuation: no statement or note title, same period header, mostly numbers
            untitled_cont = (not any(_title_line(p, k) for k in StatementType)
                             and not re.search(r"statements? of|notes? to|^note \d", head, re.I)
                             and first_years and _header_years(p) == first_years)
            if (titled_cont or untitled_cont) and _numeric_lines(p) >= 5:
                pages.append(nxt)
                nxt += 1
            else:
                break
        found[kind] = pages
    return found


def _header_years(page: Page) -> list[str]:
    """Years in the first header line that has two or more of them, e.g. ['2022', '2021', '2020']."""
    for ln in page.lines[:10]:
        ys = [t.strip(",.()") for t in ln.text.split() if YEAR_RE.match(t.strip(",.()"))]
        if len(ys) >= 2:
            return ys
    return []


# ---------------------------------------------------------------- reading a statement page
def _cells(line):
    """
    The trailing run of numeric (or dash) tokens of a line, with word boxes: (value, start, end, bbox).
    Only the trailing run counts, so numbers inside a label ("net of allowances of $174 and $189")
    are not mistaken for cells.
    """
    out = []
    for s, e, b in reversed(line.word_boxes):
        tok = line.text[s:e]
        if tok in ("$", "€", "£"):
            continue
        v = parse_cell(tok)
        if v is None or (YEAR_RE.match(tok.strip("(),.")) and not tok.startswith("$")):
            break
        out.append((v, s, e, b))
    return out[::-1]


def _columns(lines, min_count: int = 4, tol: float = 14.0):
    """Cluster right edges of numeric cells into columns (numbers are right-aligned)."""
    edges = sorted(c[3].x1 for ln in lines for c in _cells(ln) if not is_dash(ln.text[c[1]:c[2]]))
    clusters: list[list[float]] = []
    for x in edges:
        if clusters and x - clusters[-1][-1] <= tol:
            clusters[-1].append(x)
        else:
            clusters.append([x])
    cols = [float(np.median(c)) for c in clusters if len(c) >= min_count]
    # labels that contain numbers (e.g. "Note 5") produce stray clusters far to the left
    if len(cols) > 1:
        right = max(cols)
        cols = [c for c in cols if c > right - 90 * 4]
    return cols


def _periods(lines, cols, first_data_y: float) -> list[str]:
    """Period label for each column: the year in the header above, matched left to right."""
    header = [ln for ln in lines if ln.bbox.y1 <= first_data_y + 1]
    best = None
    for ln in reversed(header):
        years = [(b, ln.text[s:e].strip(",.")) for s, e, b in ln.word_boxes if YEAR_RE.match(ln.text[s:e].strip(",.()"))]
        years = [(b, y.strip("()")) for b, y in years if b.x0 > cols[0] - 200]
        if len(years) == len(cols):
            best = [y for _, y in sorted(years, key=lambda t: t[0].x0)]
            break
        if len(years) > len(cols) and best is None:
            # several years on one line, e.g. "Fiscal years ended December 31, 2022, December 25, 2021 and ..."
            best = [y for _, y in sorted(years, key=lambda t: t[0].x0)][: len(cols)]
    if best is None:
        # fewer years than numeric columns (a stray column from numbers inside labels):
        # give each year the column its right edge sits over, and leave the others unlabelled
        for ln in reversed(header):
            years = [(b, ln.text[s:e].strip(",.()")) for s, e, b in ln.word_boxes if YEAR_RE.match(ln.text[s:e].strip(",.()"))]
            years = [(b, y) for b, y in years if b.x0 > cols[0] - 200]
            if len(years) >= 2:
                lab: list[str | None] = [None] * len(cols)
                for b, y in years:
                    j = int(np.argmin([abs(b.x1 - c) for c in cols]))
                    if abs(b.x1 - cols[j]) <= 30 and lab[j] is None:
                        lab[j] = y
                if sum(x is not None for x in lab) == len(years):
                    best = lab
                    break
    if best is None:
        best = [f"col{i + 1}" for i in range(len(cols))]
    return best


def _label_of(line, first_cell_start: int | None) -> str:
    text = line.text if first_cell_start is None else line.text[:first_cell_start]
    return normalise_label(text)


def read_statement(doc: Document, kind: StatementType, pages: list[int]) -> Statement | None:
    lines = [ln for p in pages for ln in doc.page(p).lines]
    page_of = {ln.id: int(ln.id.split("-")[0][1:]) for ln in lines}
    first = doc.page(pages[0])
    cols = _columns(first.lines)
    if not cols:
        return None
    def in_cols(ln):
        return sum(1 for c in _cells(ln) if min(abs(c[3].x1 - x) for x in cols) <= 30)
    data_lines = [ln for ln in first.lines if in_cols(ln) >= max(1, len(cols) - 1) and ln.bbox.x0 < cols[0] - 60]
    first_y = min((ln.bbox.y0 for ln in data_lines), default=first.lines[0].bbox.y1)
    periods = _periods(first.lines, cols, first_y)
    if None in periods:                     # drop columns no year was printed over
        cols = [c for c, p in zip(cols, periods) if p is not None]
        periods = [p for p in periods if p is not None]
    head_text = " ".join(ln.text for ln in first.lines[:10])
    scale = detect_scale(head_text)
    title = next((t for i, t in [_title_line(first, kind) or (0, kind.value)]), kind.value)

    rows: list[LineItem] = []
    pending_label = None            # a label-only line waiting for its numbers
    section = ""
    for p in pages:
        page = doc.page(p)
        pcols = _columns(page.lines) if p != pages[0] else cols
        if len(pcols) != len(cols):
            pcols = cols
        for ln in page.lines:
            if ln.bbox.y0 < first_y - 2 and p == pages[0]:
                continue
            cells = [c for c in _cells(ln) if c[3].x1 > pcols[0] - 45]
            if not cells:
                lab = normalise_label(ln.text)
                if lab and not re.fullmatch(r"\d+|see .*|the accompanying.*|table of contents", lab, re.I):
                    if pending_label and lab[:1].islower():
                        pending_label = (pending_label[0] + " " + lab, pending_label[1])
                    else:
                        pending_label = (lab, ln)
                        if lab.endswith(":") or not lab[:1].islower() or lab.isupper():
                            section = lab
                continue
            label = _label_of(ln, cells[0][1])
            if label and pending_label and (label[:1].islower() or CONTINUES.search(pending_label[0])):
                label = pending_label[0] + " " + label
            elif not label and pending_label and abs(pending_label[1].bbox.y1 - ln.bbox.y0) < 14:
                label = pending_label[0]           # numbers set on their own baseline below/above the label
            pending_label = None
            if not label:
                continue
            values: dict[str, float | None] = {}
            cits: dict[str, Citation] = {}
            for v, s, e, b in cells:
                j = int(np.argmin([abs(b.x1 - c) for c in pcols]))
                if abs(b.x1 - pcols[j]) > 30 or periods[j] in values:
                    continue
                values[periods[j]] = v
                cits[periods[j]] = Citation(doc_id=doc.id, page=page_of[ln.id], line_id=ln.id,
                                            start=ln.start + s, end=ln.start + e, quote=ln.text[s:e], bbox=b)
            if values:
                rows.append(LineItem(label=label, values=values, citations=cits, line_id=ln.id, indent=ln.bbox.x0,
                                     section=section))
    st = Statement(type=kind, title=title, pages=pages, periods=periods, scale=scale, rows=rows, values=[])
    st.values = map_concepts(st)
    return st


# ---------------------------------------------------------------- mapping rows to concepts
# Canonical sign conventions: expenses and capital expenditure are positive amounts; income tax
# is positive for an expense and negative for a benefit, whatever way the filer prints it.
ABS_CONCEPTS = {"cost_of_revenue", "sga", "rnd", "interest_expense", "capex"}
TAX_FLIP = re.compile(r"\(expense\)|\(provision\)|benefit\s*/\s*\(|benefit \(expense\)|\(provision for\) benefit", re.I)


def _canonical(concept: str, label: str, v: float, negative_costs: bool) -> float:
    if concept in ABS_CONCEPTS:
        return abs(v)
    if concept == "income_tax":
        return -v if (TAX_FLIP.search(label) or negative_costs) else v
    return v


def _with_section(row: LineItem) -> str:
    """Per-share rows often say 'per share' only in their section heading ('Basic earnings per share:')."""
    sec = row.section.lower()
    if re.search(r"basic.*per (common )?share|per (common )?share.*basic", sec) and "diluted" not in sec:
        return "[basic eps] " + row.label
    if re.search(r"diluted.*per (common )?share|per (common )?share.*diluted", sec):
        return "[diluted eps] " + row.label
    return row.label


def map_concepts(st: Statement) -> list[FinancialValue]:
    out = []
    cost_rows = [r for r in st.rows if re.match(r"^(total )?(cost|costs) of|^selling, general|^research", r.label, re.I)]
    neg = sum(1 for r in cost_rows for v in r.values.values() if v and v < 0)
    pos = sum(1 for r in cost_rows for v in r.values.values() if v and v > 0)
    negative_costs = neg > pos
    for c in (c for c in CONCEPTS if c.statement == st.type):
        best = None
        for i, row in enumerate(st.rows):
            r = c.match(_with_section(row))
            if r is not None and (best is None or r < best[0]):
                best = (r, i)
        if best is None:
            continue
        row = st.rows[best[1]]
        per_share = c.name.startswith("eps")
        scale = 1.0 if per_share else st.scale
        for period, v in row.values.items():
            if v is None:
                continue
            out.append(FinancialValue(concept=c.name, statement=st.type, period=period,
                                      value=_canonical(c.name, row.label, v, negative_costs) * scale, reported=v,
                                      scale=scale, unit="USD/share" if per_share else "USD", label=row.label,
                                      citation=row.citations[period]))
    return out


def extract_statements(doc: Document) -> dict[StatementType, Statement]:
    out = {}
    for kind, pages in find_statement_pages(doc).items():
        st = read_statement(doc, kind, pages)
        if st:
            out[kind] = st
    return out


def value_index(statements: dict[StatementType, Statement]) -> dict[tuple[str, str], FinancialValue]:
    idx = {}
    for st in statements.values():
        for v in st.values:
            idx.setdefault((v.concept, v.period), v)
    return idx
