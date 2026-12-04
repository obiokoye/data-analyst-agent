"""HTTP API tests (FastAPI TestClient), running in demo mode with no API key."""

from __future__ import annotations

import os

os.environ["DEMO_MODE"] = "true"

from fastapi.testclient import TestClient  # noqa: E402

from app import app  # noqa: E402

client = TestClient(app)


def test_status_reports_demo_mode():
    assert client.get("/api/status").json()["demo"] is True


def test_index_serves_ui():
    res = client.get("/")
    assert res.status_code == 200 and "Data Analyst Agent" in res.text


def test_sample_then_ask():
    ds = client.post("/api/sample").json()
    assert ds["name"] == "sample_sales.csv" and ds["rows"] > 100
    assert {"name": "revenue", "dtype": "int64"} in ds["columns"]

    res = client.post("/api/ask", json={"session_id": ds["session_id"], "question": "Which region had the highest revenue?"})
    body = res.json()
    assert res.status_code == 200
    assert body["answer"].startswith("**Lagos**")
    assert body["steps"][0]["table"]["columns"] == ["region", "revenue"]


def test_upload_csv():
    csv = b"name,score\nAda,90\nObi,75\n"
    res = client.post("/api/upload", files={"file": ("scores.csv", csv, "text/csv")})
    assert res.status_code == 200
    assert res.json()["rows"] == 2 and res.json()["name"] == "scores.csv"


def test_upload_rejects_non_csv():
    res = client.post("/api/upload", files={"file": ("notes.txt", b"hello", "text/plain")})
    assert res.status_code == 422


def test_unknown_session_is_404():
    res = client.post("/api/ask", json={"session_id": "nope", "question": "hi"})
    assert res.status_code == 404


def test_empty_question_is_rejected():
    ds = client.post("/api/sample").json()
    res = client.post("/api/ask", json={"session_id": ds["session_id"], "question": ""})
    assert res.status_code == 422
