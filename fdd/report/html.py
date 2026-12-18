"""
Source-linked financial report. Every figure is a link: clicking it scrolls to an image of the
filing page with the exact cell or sentence highlighted. The report is one self-contained HTML
file, so it can be archived with the work papers.
"""
from __future__ import annotations

import base64
import html
import re
from datetime import date

import pymupdf

from ..diligence import Diligence
from ..models import BBox, Citation, Document, StatementType
from ..qa.structured import FORMULAS, METRIC_FUNCS
from ..verification.citations import verify_citation

KEY_ROWS = {
    StatementType.income: ["revenue", "cost_of_revenue", "gross_profit", "sga", "rnd", "operating_income", "interest_expense",
                           "pretax_income", "income_tax", "net_income", "eps_diluted"],
    StatementType.balance: ["cash", "receivables", "inventories", "total_current_assets", "ppe_net", "goodwill", "total_assets",
                            "accounts_payable", "total_current_liabilities", "long_term_debt", "total_liabilities", "total_equity"],
    StatementType.cash_flow: ["cfo", "depreciation_amortization", "capex", "cfi", "cff", "net_change_cash", "cash_end"],
}
LABELS = {"revenue": "Revenue", "cost_of_revenue": "Cost of revenue", "gross_profit": "Gross profit", "sga": "SG&A",
          "rnd": "R&D", "operating_income": "Operating income", "interest_expense": "Interest expense",
          "pretax_income": "Pre-tax income", "income_tax": "Income tax", "net_income": "Net income (parent)",
          "eps_diluted": "Diluted EPS", "cash": "Cash and equivalents", "receivables": "Receivables", "inventories": "Inventories",
          "total_current_assets": "Total current assets", "ppe_net": "PP&E, net", "goodwill": "Goodwill", "total_assets": "Total assets",
          "accounts_payable": "Accounts payable", "total_current_liabilities": "Total current liabilities",
          "long_term_debt": "Long-term debt", "total_liabilities": "Total liabilities", "total_equity": "Total equity",
          "cfo": "Operating cash flow", "depreciation_amortization": "D&A", "capex": "Capital expenditure",
          "cfi": "Investing cash flow", "cff": "Financing cash flow", "net_change_cash": "Net change in cash",
          "cash_end": "Ending cash (roll-forward)"}
RATIOS = ["gross_margin", "operating_margin", "net_margin", "ebitda_margin", "current_ratio", "debt_to_equity",
          "return_on_assets", "effective_tax_rate", "capex_to_revenue", "free_cash_flow", "interest_coverage", "cash_conversion"]
RATIO_INPUTS = {
    "gross_margin": ["revenue", "cost_of_revenue"], "operating_margin": ["operating_income", "revenue"],
    "net_margin": ["net_income", "revenue"], "ebitda_margin": ["operating_income", "depreciation_amortization", "revenue"],
    "current_ratio": ["total_current_assets", "total_current_liabilities"], "debt_to_equity": ["long_term_debt", "total_equity"],
    "return_on_assets": ["net_income", "total_assets"], "effective_tax_rate": ["income_tax", "pretax_income"],
    "capex_to_revenue": ["capex", "revenue"], "free_cash_flow": ["cfo", "capex"],
    "interest_coverage": ["operating_income", "interest_expense"], "cash_conversion": ["cfo", "net_income"],
}
UNITS = {"current_ratio": "x", "debt_to_equity": "x", "interest_coverage": "x", "cash_conversion": "x", "free_cash_flow": "usd"}


def citation_boxes(doc: Document, c: Citation) -> list[BBox]:
    """Boxes covering a citation: the cell's own box, or every word of the cited sentence."""
    if c.bbox:
        return [c.bbox]
    page = doc.page(c.page)
    chk = verify_citation(doc, c)
    s, e = chk.found_at if chk.found_at else (c.start, c.end)
    out = []
    for ln in page.lines:
        if ln.end <= s or ln.start >= e:
            continue
        ws = [b for ws_, we_, b in ln.word_boxes if ln.start + we_ > s and ln.start + ws_ < e]
        if ws:
            out.append(BBox(x0=min(b.x0 for b in ws), y0=min(b.y0 for b in ws), x1=max(b.x1 for b in ws), y1=max(b.y1 for b in ws)))
    return out


class _Sources:
    """Collects cited spans; renders each cited page once with all its highlights."""
    def __init__(self, doc: Document):
        self.doc = doc
        self.items: list[tuple[str, Citation, str]] = []

    def link(self, text: str, c: Citation | None, title: str = "") -> str:
        if c is None:
            return html.escape(text)
        sid = f"s{len(self.items)}"
        self.items.append((sid, c, title))
        ok = verify_citation(self.doc, c).ok
        return (f'<a class="src{"" if ok else " bad"}" href="#{sid}" data-sid="{sid}" title="page {c.page}: '
                f'{html.escape(c.quote[:120])}">{html.escape(text)}</a>')

    def render_text(self) -> str:
        """For sources without page images (HTML filings): page text with cited spans highlighted."""
        by_page: dict[int, list] = {}
        for sid, c, title in self.items:
            chk = verify_citation(self.doc, c)
            s, e = chk.found_at if chk.found_at else (c.start, c.end)
            by_page.setdefault(c.page, []).append((s, e, sid, title))
        out = []
        for p in sorted(by_page):
            text = self.doc.page(p).text
            spans = sorted(by_page[p])
            parts, pos = [], 0
            for s, e, sid, title in spans:
                if s < pos:
                    continue
                parts.append(html.escape(text[pos:s]))
                parts.append(f'<mark class="hl" id="{sid}" data-sid="{sid}" title="{html.escape(title)}">{html.escape(text[s:e])}</mark>')
                pos = e
            parts.append(html.escape(text[pos:]))
            out.append(f'<div class="page" id="page{p}"><div class="pghead">Page {p}</div>'
                       f'<pre class="pgtext">{"".join(parts)}</pre></div>')
        return "\n".join(out)

    def render(self, zoom: float = 1.4) -> str:
        if not self.items:
            return ""
        if not self.doc.source_path or not self.doc.source_path.lower().endswith(".pdf"):
            return self.render_text()
        pdf = pymupdf.open(self.doc.source_path)
        by_page: dict[int, list] = {}
        for sid, c, title in self.items:
            by_page.setdefault(c.page, []).append((sid, c, title))
        out = []
        for p in sorted(by_page):
            page = self.doc.page(p)
            pix = pdf[p - 1].get_pixmap(matrix=pymupdf.Matrix(zoom, zoom))
            img = base64.b64encode(pix.tobytes("jpg", jpg_quality=72)).decode()
            boxes = []
            for sid, c, title in by_page[p]:
                for i, b in enumerate(citation_boxes(self.doc, c)):
                    boxes.append(f'<div class="hl" id="{sid if i == 0 else sid + "_" + str(i)}" data-sid="{sid}" '
                                 f'style="left:{b.x0 / page.width * 100:.2f}%;top:{b.y0 / page.height * 100:.2f}%;'
                                 f'width:{(b.x1 - b.x0) / page.width * 100 + 0.3:.2f}%;height:{(b.y1 - b.y0) / page.height * 100 + 0.2:.2f}%"'
                                 f' title="{html.escape(title)}"></div>')
            out.append(f'<div class="page" id="page{p}"><div class="pghead">Page {p}</div><div class="pgimg">'
                       f'<img alt="Page {p} of the filing" src="data:image/jpeg;base64,{img}">{"".join(boxes)}</div></div>')
        return "\n".join(out)


def _money(v: float, scale: float = 1e6) -> str:
    if v is None:
        return ""
    if abs(scale) > 1:
        return f"{v / scale:,.0f}"
    s = f"{v:,.3f}".rstrip("0")
    return s + "0" * (2 - len(s.split(".")[1])) if "." in s else s


def _fmt_ratio(name, v):
    u = UNITS.get(name, "pct")
    return f"{v:.2f}x" if u == "x" else f"${v / 1e6:,.0f}m" if u == "usd" else f"{v * 100:.1f}%"


CSS = """
body{font-family:-apple-system,Segoe UI,Helvetica,Arial,sans-serif;color:#191919;margin:0;line-height:1.45;font-size:14.5px}
.wrap{display:grid;grid-template-columns:minmax(560px,1fr) minmax(420px,46%);height:100vh}
.left{overflow-y:auto;padding:22px 28px}.right{overflow-y:auto;background:#eef0f3;padding:14px;border-left:1px solid #d9dce1}
h1{font-size:23px;margin:0 0 2px}h2{font-size:17px;margin:28px 0 6px;border-bottom:1px solid #e4e6ea;padding-bottom:3px}
.sub{color:#666;font-size:13px}.kpis{display:grid;grid-template-columns:repeat(4,1fr);gap:10px;margin:16px 0}
.kpi{border:1px solid #e4e6ea;border-radius:8px;padding:9px 11px}.kpi b{display:block;font-size:20px}.kpi span{color:#666;font-size:12px}
table{border-collapse:collapse;width:100%;font-size:13px;margin:6px 0}th,td{padding:4px 7px;border-bottom:1px solid #eee;text-align:right}
th:first-child,td:first-child{text-align:left}thead th{color:#666;font-weight:600}
a.src{color:#1559b0;text-decoration:none;border-bottom:1px dotted #1559b0}a.src.bad{color:#b42318;border-color:#b42318}
a.src:hover{background:#fff3c4}.ok{color:#08782c}.fail{color:#b42318}.skip{color:#8a6100}
.f{border-left:3px solid #c9ced6;padding:6px 10px;margin:7px 0;background:#fafbfc}.f.medium{border-color:#e08a00}.f.high{border-color:#b42318}
.f.low{border-color:#c0a200}.f b{display:block}.tag{font-size:11px;background:#eef0f3;border-radius:4px;padding:1px 6px;margin-left:6px;color:#444}
.page{margin:0 0 18px}.pghead{font-size:12px;color:#555;margin:0 0 3px}.pgimg{position:relative}.pgimg img{width:100%;display:block;box-shadow:0 1px 4px rgba(0,0,0,.15)}
.hl{position:absolute;background:rgba(255,200,0,.28);outline:1.5px solid rgba(214,150,0,.9);border-radius:2px}
.hl.flash{background:rgba(255,120,0,.55);outline:2.5px solid #d9480f}
pre.pgtext{background:#fff;padding:10px;font-size:11.5px;white-space:pre-wrap;box-shadow:0 1px 4px rgba(0,0,0,.15)}
mark.hl{position:static;padding:0 1px}.note{color:#666;font-size:12.5px}
@media print{.wrap{display:block;height:auto}.left,.right{overflow:visible}}
"""
JS = """
document.querySelectorAll('a.src').forEach(a=>a.addEventListener('click',e=>{e.preventDefault();
 const sid=a.dataset.sid;const boxes=document.querySelectorAll('.hl[data-sid="'+sid+'"]');if(!boxes.length)return;
 document.querySelectorAll('.hl.flash').forEach(b=>b.classList.remove('flash'));
 boxes.forEach(b=>b.classList.add('flash'));boxes[0].scrollIntoView({behavior:'smooth',block:'center'});}));
"""


def _more_links(src, values, title: str) -> str:
    """Links to every cited line behind a figure beyond the first, so each input can be checked."""
    cits = [c for v in values for c in (v.components or [v.citation])]
    first = values[0].citation
    rest = [c for c in cits if (c.page, c.start) != (first.page, first.start)]
    return f"<sup>{''.join(src.link('+', c, title) for c in rest)}</sup>" if rest else ""


COV_QUALIFIER = re.compile(r"((?:recourse|total|consolidated|net|funded|senior|secured|adjusted)\s+)+$", re.I)


def _covenant_label(c) -> str:
    """The covenant as the filing names it ("recourse debt to adjusted operating cash flow"), else the metric."""
    from ..analysis.covenants import METRICS
    pat = next((pt for name, pt, _ in METRICS if name == c.metric), None)
    q = re.sub(r"\s+", " ", c.citation.quote)
    m = pat.search(q) if pat else None
    if not m:
        return c.metric.replace("_", " ")
    lead = COV_QUALIFIER.search(q[:m.start()])
    return (lead.group(0) if lead else "") + m.group(0)


def render_report(d: Diligence) -> str:
    a = d.analysis
    doc, facts, periods = a.doc, a.index, a.periods[:2]
    src = _Sources(doc)
    e = html.escape
    s = d.summary()
    checks = s["checks"]
    body = [f"<h1>{e(doc.company or doc.id)} — {e(doc.form or 'filing')} {doc.fiscal_year or ''}</h1>",
            f'<div class="sub">{e(doc.name)} · {len(doc.pages)} pages · SHA-256 {doc.sha256[:16]}… · generated {date.today()}</div>',
            '<div class="kpis">',
            f'<div class="kpi"><b>{s["values_extracted"]}</b><span>statement values extracted, each cited</span></div>',
            f'<div class="kpi"><b class="{"fail" if checks["fail"] else "ok"}">{checks["pass"]}/{checks["pass"] + checks["fail"]}</b>'
            f'<span>accounting identities hold</span></div>',
            f'<div class="kpi"><b>{len(d.tied_claims)}</b><span>MD&A figures tied to the statements</span></div>',
            f'<div class="kpi"><b class="{"fail" if d.contradictions else "ok"}">{len(d.contradictions)}</b><span>contradictions</span></div>',
            "</div>",
            '<p class="note">Every figure links to the filing page on the right, with the source cell or sentence highlighted. '
            'Red links are citations that failed verification. Statement values in millions except per-share data.</p>']
    # statements
    for kind, rows in KEY_ROWS.items():
        if kind not in a.statements:
            continue
        st = a.statements[kind]
        pers = [p for p in st.periods if p in periods] or st.periods[:2]
        body.append(f"<h2>{e(st.title)} <span class='tag'>p. {', '.join(map(str, st.pages))}</span></h2>")
        body.append("<table><thead><tr><th>Line item</th>" + "".join(f"<th>{p}</th>" for p in pers) + "<th>As labelled in the filing</th></tr></thead><tbody>")
        for c in rows:
            vals = [facts.get((c, p)) or d.facts.get((c, p)) for p in pers]
            if not any(vals):
                continue
            cells = "".join(f"<td>{src.link(_money(v.value, v.scale if v.scale > 1 else 1), v.citation, LABELS[c] + ' ' + p) if v else ''}"
                            f"{_more_links(src, [v], LABELS[c] + ' ' + p) if v else ''}</td>" for v, p in zip(vals, pers))
            v0 = next(v for v in vals if v)
            lab = f"not printed as one line — {v0.label}" if v0.derivation else v0.label
            body.append(f"<tr><td>{LABELS[c]}{'<sup>Σ</sup>' if v0.derivation else ''}</td>{cells}<td class='note'>{e(lab[:110])}</td></tr>")
        body.append("</tbody></table>")
    # identity checks
    body.append("<h2>Accounting identity checks</h2><table><thead><tr><th>Check</th><th>Period</th><th>Result</th><th>Difference</th></tr></thead><tbody>")
    for c in a.checks:
        cls = {"pass": "ok", "fail": "fail", "skipped": "skip"}[c.status.value]
        diff = "" if c.difference is None else src.link(f"{c.difference / 1e6:,.0f}", c.citations[0] if c.citations else None, c.name)
        body.append(f"<tr><td>{e(c.name)}<div class='note'>{e(c.detail)}</div></td><td>{c.period or ''}</td>"
                    f"<td class='{cls}'>{c.status.value}</td><td>{diff}</td></tr>")
    body.append("</tbody></table>")
    # ratios
    body.append("<h2>Key ratios</h2><table><thead><tr><th>Ratio</th>" + "".join(f"<th>{p}</th>" for p in periods) +
                "<th>Formula</th></tr></thead><tbody>")
    afacts, notes = d.facts, d.notes
    used_derivations: dict[str, str] = {}
    for r in RATIOS:
        cells = []
        inputs = list(RATIO_INPUTS[r])
        for p in periods:
            ins = {c: afacts.get((c, p)) for c in inputs}
            if ins.get("operating_income") is None and r in ("ebitda_margin", "interest_coverage") and afacts.get(("ebit", p)):
                ins["operating_income"] = afacts[("ebit", p)]          # EBIT stands in where no operating income is printed
            reason = notes.get(f"{r}:{p}") or notes.get(r)
            missing = [c for c, v in ins.items() if v is None]
            if reason or missing:
                why = reason or "not reported: " + ", ".join(LABELS.get(c, c).lower() for c in missing)
                mark = "n.m." if why.startswith(("n.m.", "not meaningful")) else "–"
                cells.append(f"<td class='note' title='{e(why)}'>{mark}</td>")
                continue
            try:
                v = METRIC_FUNCS[r]({c: x.value for c, x in ins.items()})
            except ZeroDivisionError:
                cells.append("<td></td>")
                continue
            for x in ins.values():
                if x.derivation:
                    used_derivations[LABELS.get(x.concept, x.concept.upper() if x.concept == "ebit" else x.concept)] = \
                        x.derivation if x.derivation.startswith(x.label.split(" ")[0][:4]) or x.concept == "ebit" \
                        else f"{x.label}: {x.derivation}"
            first = next(iter(ins.values()))
            cells.append(f"<td>{src.link(_fmt_ratio(r, v), first.citation, r)}{_more_links(src, list(ins.values()), r)}</td>")
        why = sorted({v for k, v in notes.items() if k == r or k.startswith(r + ":")})
        note = FORMULAS[r] + (f" — {'; '.join(why)}" if why else "")
        if r in ("ebitda_margin", "interest_coverage") and not any(k[0] == "operating_income" for k in afacts) \
                and any(k[0] == "ebit" for k in afacts):
            note += " — EBIT (pre-tax income + interest expense) used in place of operating income"
        body.append(f"<tr><td>{r.replace('_', ' ').capitalize()}</td>{''.join(cells)}<td class='note'>{e(note)}</td></tr>")
    body.append("</tbody></table>")
    if used_derivations:
        body.append("<p class='note'>Built from printed lines (not a single line in the filing): " +
                    "; ".join(f"{e(k)} = {e(v)}" for k, v in used_derivations.items()) + ".</p>")

    def finding(f):
        links = " ".join(src.link(f"p.{c.page}", c, f.title) for c in f.citations[:8])
        rv = '<span class="tag">review</span>' if f.needs_review else ""
        return f'<div class="f {f.severity}"><b>{e(f.title)}{rv}</b>{e(f.detail)} <span class="note">{links}</span></div>'

    body.append("<h2>Accounting anomaly screens</h2>" + "".join(finding(f) for f in d.anomalies))
    body.append("<h2>Debt covenants</h2>")
    if d.covenants:
        body.append("<table><thead><tr><th>Covenant</th><th>Limit</th><th>Facility</th><th>Compliance stated</th><th>Source</th></tr></thead><tbody>")
        for c in d.covenants:
            lim = f"{c.direction} {c.threshold:g}" if c.threshold is not None else f"{c.direction}, level not disclosed"
            comp = {True: "yes", False: "no", None: "not stated"}[c.in_compliance_stated]
            body.append(f"<tr><td>{e(_covenant_label(c))}</td><td>{lim}</td><td>{e(c.facility or '')}</td><td>{comp}</td>"
                        f"<td>{src.link('p.' + str(c.citation.page), c.citation, c.metric)}</td></tr>")
        body.append("</tbody></table>" + "".join(finding(f) for f in d.covenant_findings if f.metrics.get("approx_ratio") is not None))
    else:
        body.append("<p class='note'>No financial maintenance covenants found in the filing.</p>")
    body.append("<h2>Management's discussion and analysis</h2>")
    if d.mdna_pages:
        t = d.mdna_tone
        body.append(f"<p class='note'>Pages {d.mdna_pages[0]}–{d.mdna_pages[-1]} · {t.get('words', 0):,} words · net tone "
                    f"{t.get('net_tone', 0):+.2%} · uncertainty {t.get('uncertainty', 0):.2%} · litigious {t.get('litigious', 0):.2%} · "
                    f"{t.get('forward_looking_sentences', 0)} forward-looking sentences</p>")
    body.append("<h3>Contradictions</h3>" + ("".join(finding(f) for f in d.contradictions) or
                "<p class='ok'>None: no company-level figure in MD&A disagrees with the statements, and the statements agree with each other.</p>"))
    if d.tied_claims:
        body.append("<h3>MD&A figures tied to the statements</h3><table><tbody>")
        for tc in d.tied_claims:
            sc = tc["statement_citations"]
            body.append(f"<tr><td>{src.link(tc['claim'][:180], tc['citation'], 'MD&A')}</td><td class='ok'>ties to "
                        f"{src.link(tc['periods'][0], sc[0], 'statement')} / {src.link(tc['periods'][1], sc[1], 'statement')}</td></tr>")
        body.append("</tbody></table>")
    drivers = [f for f in d.mdna_findings if f.kind == "mdna_driver"][:6]
    if drivers:
        body.append("<h3>Drivers management cites</h3>" + "".join(
            f"<div class='f'>{src.link(f.detail[:300], f.citations[0], 'driver')}</div>" for f in drivers))
    body.append("<p class='note' style='margin-top:30px'>Generated by ai-financial-due-diligence. Findings are screens for a "
                "reviewer, not conclusions. Not investment advice.</p>")
    viewer = src.render()
    return (f"<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'><title>Due diligence — {e(doc.id)}</title>"
            f"<style>{CSS}</style></head><body><div class='wrap'><div class='left'>{''.join(body)}</div>"
            f"<div class='right'>{viewer}</div></div><script>{JS}</script></body></html>")
