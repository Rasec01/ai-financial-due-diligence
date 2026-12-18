import yaml

from fdd.models import StatementType
from fdd.verification.citations import verify_value_citation

from .conftest import ROOT, filing


def test_fixture_statements_values_and_citations(example):
    idx = example.index
    assert idx[("revenue", "2024")].value == 1_100e6
    assert idx[("cost_of_revenue", "2024")].value == 660e6
    assert idx[("interest_expense", "2024")].value == 40e6       # printed (40): canonical expense is positive
    assert idx[("eps_diluted", "2023")].value == 1.20
    assert idx[("total_equity", "2024")].value == 600e6
    assert set(example.statements) == set(StatementType)
    for v in example.values:
        assert verify_value_citation(example.doc, v).ok


def test_fixture_identities_and_xbrl_pass(example):
    assert example.checks and all(c.status.value == "pass" for c in example.checks)
    assert any(c.name.startswith("XBRL tie-out") for c in example.checks)


def _score(doc_id):
    from eval.extraction import score
    a = filing(doc_id)
    g = yaml.safe_load(open(ROOT / f"data/annotations/{doc_id}.yaml", encoding="utf-8"))
    return score(a.doc, a.values, g)


def test_regression_3m():
    s = _score("3M_2022_10K")
    assert s.wrong == 0 and s.recall >= 0.98 and s.citation_ok == s.correct


def test_regression_boeing_negative_values_and_restricted_cash():
    s = _score("BOEING_2022_10K")
    assert s.wrong == 0 and s.recall >= 0.98
