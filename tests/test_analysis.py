import copy

from fdd.analysis.contradictions import check_claims
from fdd.analysis.covenants import extract_covenants
from fdd.analysis.mdna import extract_claims, locate_mdna
from fdd.diligence import run_diligence


def test_covenant_extracted_with_threshold_and_compliance(example):
    covs = extract_covenants(example.doc)
    assert [(c.metric, c.direction, c.threshold, c.in_compliance_stated) for c in covs] == [("leverage_ratio", "max", 3.5, True)]


def test_mdna_claims_tie_out(example):
    d = run_diligence(example)
    assert len(d.tied_claims) == 2 and not d.contradictions


def test_injected_contradiction_is_detected(example):
    doc = copy.deepcopy(example.doc)
    pages = locate_mdna(doc)
    for p in pages:
        pg = doc.page(p)
        pg.text = pg.text.replace("by $100 million, or 10%", "by $100 million, or 16%")
    found = check_claims(extract_claims(doc, pages), example.index, example.periods, doc.id)
    assert any("16.0%" in f.detail for f in found)


def test_review_queue_receives_flagged_items(example, tmp_path):
    from fdd.review.queue import ReviewQueue
    q = ReviewQueue(tmp_path / "r.db")
    i = q.add(example.doc.id, "value", "test", {"x": 1})
    q.decide(i, "corrected", "cesar", {"concept": "revenue", "period": "2024", "reported": 1100})
    assert q.get(i).status == "corrected" and q.export_corrections()[0]["reviewed_by"] == "cesar"


# ---- regressions from running the reports on all nine filings -------------------------------------

def test_driver_filter_rejects_table_rows_and_contents_lines():
    from fdd.analysis.mdna import is_prose
    assert is_prose("Operating profit growth was primarily driven by net revenue growth and productivity savings.")
    for junk in ["Note 10 – Net Income Attributable to PepsiCo per Common Share 101",
                 "Increase/(decrease) due to: Total organic growth/productivity and other 1.0 0.56 0.7 1.07",
                 "Net income attributable to Amcor plc $ 1,048 7.1 % $ 805 5.5 % 29",
                 "Total Domestic segment stores 991 13 (20) 984 9 (15) 978"]:
        assert not is_prose(junk), junk


def test_level_then_change_claim_is_parsed():
    from fdd.analysis.mdna import CLAIM_LEVEL
    m = CLAIM_LEVEL.search("Net revenue for 2022 was $23.6 billion, an increase of 44% compared to 2021 net revenue of $16.4 billion.")
    assert m and m.group("level") == "23.6" and m.group("dir") == "increase" and m.group("chg").startswith("44")


def test_cash_held_for_sale_closes_the_cash_identity():
    from .conftest import filing
    a = filing("AMCOR_2023_10K")
    assert not [c for c in a.checks if c.status.value == "fail"]
    assert a.index[("cash_reclassified", "2022")].value == -75e6


def test_mdna_stops_at_item_7a_mid_page():
    from .conftest import filing
    from fdd.analysis.mdna import locate_mdna
    pages = locate_mdna(filing("PEPSICO_2022_10K").doc)
    assert pages[0] == 31 and pages[-1] < 70


def test_ratios_built_from_printed_parts_or_marked_not_meaningful():
    from .conftest import filing
    from fdd.analysis.derived import analysis_facts
    facts, notes = analysis_facts(filing("BOEING_2022_10K"))
    cor = facts[("cost_of_revenue", "2022")]
    assert cor.value == (53969 + 9109) * 1e6 and len(cor.components) == 2 and cor.derivation
    assert notes["debt_to_equity:2022"].startswith("n.m.")
    facts, notes = analysis_facts(filing("CVSHEALTH_2022_10K"))
    assert ("cost_of_revenue", "2022") not in facts and notes["gross_margin"].startswith("not meaningful")


def test_driver_excludes_sensitivities_and_strategy_statements():
    from fdd.analysis.mdna import is_driver
    assert is_driver("Net revenue grew 19%, primarily driven by effective net pricing and a 2-percentage-point contribution.")
    assert not is_driver("Assuming year-end 2022 investment levels, a 1-percentage-point increase in interest rates "
                         "would have decreased our net interest expense by $30 million, due to variable rate debt.")
    assert not is_driver("We are driven by an approach called pep+, a strategic transformation that will create growth in 2025.")
