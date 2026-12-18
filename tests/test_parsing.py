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
