from fdd.qa.answer import ask
from fdd.qa.structured import answer_structured


def test_structured_values_and_ratios(example):
    p = example.periods
    assert answer_structured("What was revenue in 2024?", example.index, p).value == 1_100e6
    assert abs(answer_structured("What was the gross margin in 2024?", example.index, p).value - 0.4) < 1e-9
    assert abs(answer_structured("What was the current ratio in 2024?", example.index, p).value - 530 / 300) < 1e-9
    g = answer_structured("How did revenue change from 2023 to 2024?", example.index, p)
    assert abs(g.value - 0.10) < 1e-9 and "+10.0%" in g.answer
    ebitda = answer_structured("What was EBITDA in 2024?", example.index, p)
    assert ebitda.value == 300e6


def test_segment_questions_are_not_answered_from_totals(example):
    assert answer_structured("Which segment grew revenue the most in 2024?", example.index, example.periods) is None


def test_answers_are_verified_and_cited(example):
    r = ask("What was net income in 2024?", example)
    assert r.method == "structured" and r.verified and r.value == 150e6
    assert r.evidence and r.evidence[0].quote == "150"
