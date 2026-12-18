from fastapi.testclient import TestClient

from fdd.api.app import app

from .conftest import FIXTURE


def test_upload_ask_verify_review():
    c = TestClient(app)
    with open(FIXTURE, "rb") as f:
        r = c.post("/documents", files={"file": ("example_ixbrl.htm", f, "text/html")})
    assert r.status_code == 200, r.text
    doc_id = r.json()["doc_id"]
    assert r.json()["checks"]["fail"] == 0
    vals = c.get(f"/documents/{doc_id}/statements", params={"concept": "revenue", "period": "2024"}).json()
    assert vals[0]["value"] == 1_100e6 and vals[0]["citation"]["quote"] == "1,100"
    a = c.post(f"/documents/{doc_id}/ask", json={"question": "What was the operating margin in 2024?"}).json()
    assert a["verified"] and abs(a["value"] - 240 / 1100) < 1e-9
    bad = c.post(f"/documents/{doc_id}/verify", json={"answer": "Net sales were $2.0 billion in 2024.",
                                                       "citations": [vals[0]["citation"]]}).json()
    assert bad["hallucination"] and bad["citations_valid"] == [True]
    assert c.get(f"/documents/{doc_id}/covenants").json()[0]["threshold"] == 3.5
    assert "<html" in c.get(f"/documents/{doc_id}/report").text
    assert isinstance(c.get("/review").json(), list)
