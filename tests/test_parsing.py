from fdd.parsing.numbers import detect_scale, numbers_in_text, parse_cell


def test_statement_cells():
    assert parse_cell("34,229") == 34229
    assert parse_cell("(2,724)") == -2724
    assert parse_cell("($4,935)") == -4935
    assert parse_cell("$55,893") == 55893
    assert parse_cell("—") == 0.0
    assert parse_cell("0.705") == 0.705
    assert parse_cell("$") is None and parse_cell("Net") is None


def test_scale_from_header():
    assert detect_scale("(Millions, except per share amounts)") == 1e6
    assert detect_scale("$ in thousands") == 1e3
    assert detect_scale("Consolidated Balance Sheets") == 1.0


def test_numbers_in_prose_skip_codes_and_tag_years():
    got = [(n["raw"], n["value"]) for n in numbers_in_text("3M's net sales were $34.2 billion in 2022 (Form 10-K, Q4).") if not n["year"]]
    assert len(got) == 1 and got[0][0] == "$34.2 billion" and abs(got[0][1] - 34.2e9) < 1
    assert [n["number"] for n in numbers_in_text("margin of 43.8%") if n["percent"]] == [43.8]
    assert numbers_in_text("in 2022")[0]["year"]


def test_html_layout_and_xbrl(example):
    doc = example.doc
    assert len(doc.pages) >= 5
    assert {f["name"] for f in doc.xbrl_facts} >= {"us-gaap:Revenues", "us-gaap:Assets"}
    assert all(f["period"] in ("2023", "2024") for f in doc.xbrl_facts)


# ---- generalisation fixes found on Microsoft and Activision Blizzard 10-Ks ------------------------

def _page(lines):
    from fdd.models import BBox, Line, Page
    out, off = [], 0
    for i, t in enumerate(lines):
        out.append(Line(id=f"p1-l{i}", text=t, start=off, end=off + len(t), bbox=BBox(x0=0, y0=i * 10, x1=100, y1=i * 10 + 8),
                        word_boxes=[]))
        off += len(t) + 1
    return Page(number=1, width=600, height=800, text="\n".join(lines), lines=out)


def test_statement_titles_after_a_heading_and_in_reverse_word_order():
    from fdd.extraction.statements import _title_line
    from fdd.models import StatementType as T
    p = _page(["PART II", "Item 8", "ITEM 8. FINANCIAL STATEMENTS AND SUPPLEMENTARY DATA", "INCOME STATEMENTS"])
    assert _title_line(p, T.income)[1] == "INCOME STATEMENTS"
    assert _title_line(_page(["PART II", "CASH FLOWS STATEMENTS"]), T.cash_flow)
    # a sentence that mentions the statement is not its title
    assert _title_line(_page(["Gains recognized in our consolidated income statements were as follows:"]), T.income) is None


def test_summary_tables_titled_like_statements_are_not_statements():
    from fdd.extraction.statements import SUMMARY_TITLE
    assert SUMMARY_TITLE.search("Consolidated Statements of Operations Data")
    assert not SUMMARY_TITLE.search("Consolidated Statements of Operations")


def test_closing_bracket_printed_apart_is_joined_to_its_number():
    from fdd.parsing.pdf import _join_split_brackets
    ws = [(10, 0, 40, 8, "Net"), (400, 0, 430, 8, "(43,935"), (431, 0, 434, 8, ")"), (480, 0, 510, 8, "8,408")]
    out = _join_split_brackets(ws)
    assert [w[4] for w in out] == ["Net", "(43,935)", "8,408"] and out[1][2] == 434


def test_label_that_runs_on_to_the_next_line():
    from fdd.extraction.statements import CONTINUES
    assert CONTINUES.search("Accounts receivable, net of allowances of $36 and $83, at December 31, 2021 and")
    assert not CONTINUES.search("Cash and cash equivalents")


def test_cash_flow_totals_worded_without_activities():
    from fdd.extraction.taxonomy import CONCEPTS
    by = {c.name: c for c in CONCEPTS}
    import re
    for concept, label in [("cfo", "net cash from operations"), ("cff", "net cash from (used in) financing"),
                           ("cfi", "net cash used in investing"), ("rnd", "product development")]:
        assert any(re.search(p, label, re.I) for p in by[concept].patterns), (concept, label)
