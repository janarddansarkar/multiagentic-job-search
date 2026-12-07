import shutil
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from jobagent.config import load_profile
from jobagent.factbank import load_fact_bank
from jobagent.setup_app.server import create_app

REPO = Path(__file__).resolve().parent.parent
RESUME = b"""Asha Rao
asha@example.com  +91 98765 43210  linkedin.com/in/asharao  github.com/asharao
7 years of experience building ML systems.

Acme Corp | Senior Engineer
- Built a RAG pipeline with LangGraph and FAISS that cut support handling time by 30 percent
- Fine-tuned an LLM with LoRA for ticket classification across 12 product lines
"""


@pytest.fixture
def root(tmp_path):
    for p in ("config/search_profile.yaml", "data/applicant.example.yaml", ".env.example"):
        (tmp_path / p).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(REPO / p, tmp_path / p)
    return tmp_path


@pytest.fixture
def client(root):
    return TestClient(create_app(root), base_url="http://127.0.0.1:8765")


def test_resume_upload_extracts(client, root):
    r = client.post("/api/resume", files={"file": ("cv.txt", RESUME)})
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["contact"]["email"] == "asha@example.com" and j["contact"]["first_name"] == "Asha"
    assert {"rag", "langgraph", "faiss", "lora"} <= set(j["skills"]) or {"rag", "langgraph", "faiss"} <= set(j["skills"])
    assert len(j["facts"]) == 2 and j["facts"][0]["source"] == "Acme Corp"
    assert "agentic" in j["titles"] and j["years"] == 7
    assert (root / "resume/uploaded_resume.txt").exists()


def test_bad_upload_rejected(client):
    assert client.post("/api/resume", files={"file": ("x.exe", b"MZ" * 100)}).status_code == 400
    assert client.post("/api/resume", files={"file": ("x.txt", b"tiny")}).status_code == 400


def test_save_writes_loadable_files(client, root):
    st = client.get("/api/state").json()
    facts = client.post("/api/resume", files={"file": ("cv.txt", RESUME)}).json()["facts"]
    payload = {"applicant": {"first_name": "Asha", "last_name": "Rao", "email": "a@b.co", "phone": "+91 1", "location": "Bangalore",
                             "answers": [{"match": "notice", "answer": "30 days"}]},
               "profile": {**st["profile"], "titles": {**st["profile"]["titles"], "agentic": ["Agent Engineer", "agent engineer"]},
                           "threshold": 70, "greenhouse": ["anthropic"]},
               "facts": facts, "env": {"GOOGLE_API_KEY": "k123", "GMAIL_ADDRESS": "me@gmail.com"}}
    r = client.post("/api/save", json=payload)
    assert r.status_code == 200, r.text
    prof = load_profile(root / "config/search_profile.yaml")
    assert prof["scoring"]["threshold"] == 70 and prof["titles"]["agentic"] == ["Agent Engineer"]
    assert len(load_fact_bank(root / "data/fact_bank.yaml")) == 2
    assert yaml.safe_load((root / "data/applicant.yaml").read_text())["first_name"] == "Asha"
    env = (root / ".env").read_text()
    assert "GOOGLE_API_KEY=k123" in env and "APPROVAL_SECRET=change-me" not in env
    assert oct((root / ".env").stat().st_mode & 0o777) == "0o600"
    assert (root / "config/search_profile.yaml.bak").exists()


def test_save_validation(client):
    st = client.get("/api/state").json()
    base = {"applicant": {"first_name": "A"}, "profile": st["profile"], "facts": [], "env": {}}
    assert client.post("/api/save", json=base).status_code == 400  # missing last name etc.
    ok = {**base, "applicant": {"first_name": "A", "last_name": "B", "email": "a@b.co", "phone": "1", "location": "x",
                                "answers": [{"match": "(", "answer": "x"}]}}
    assert "regex" in client.post("/api/save", json=ok).json()["detail"]
    dup = {**ok, "applicant": {**ok["applicant"], "answers": []},
           "facts": [{"id": "a", "source": "s", "text": "t"}, {"id": "a", "source": "s", "text": "t"}]}
    assert client.post("/api/save", json=dup).status_code == 400


def test_foreign_host_rejected(root):
    c = TestClient(create_app(root), base_url="http://evil.example")
    assert c.get("/api/state").status_code == 403
    c2 = TestClient(create_app(root), base_url="http://127.0.0.1:8765")
    assert c2.post("/api/save", json={}, headers={"Origin": "http://evil.example"}).status_code == 403
