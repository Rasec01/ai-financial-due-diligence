from pathlib import Path

import pytest

from fdd.pipeline import analyse, load_document

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests/fixtures/example_ixbrl.htm"
FILINGS = ROOT / "data/filings"


@pytest.fixture(scope="session")
def example():
    return analyse(load_document(FIXTURE, cache=False))


def filing(doc_id: str):
    p = FILINGS / f"{doc_id}.pdf"
    if not p.exists():
        pytest.skip(f"{p.name} not downloaded (python scripts/fetch_data.py)")
    return analyse(load_document(p))
