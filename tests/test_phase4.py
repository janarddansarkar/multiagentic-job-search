import pytest

from jobagent import db
from jobagent.agents.notifier import Notifier, compose
from jobagent.agents.registry import build_agents
from jobagent.config import load_profile
from jobagent.orchestrator import Orchestrator
from jobagent.statuses import Status
from jobagent.tokens import make_token, subject_tag
from tests.test_phase2 import fake_fetch
from tests.test_phase3 import RICH, fake_compile, good_answer, llm_model, resume_dir  # noqa: F401

P = load_profile()
ME = "me@example.com"
SECRET = "s3cret"


class FakeMailbox:
    def __init__(self):
        self.sent, self.inbox = [], []

    def send(self, to, subject, body, attachments=()):
        self.sent.append({"to": to, "subject": subject, "body": body, "attachments": list(attachments)})

    def fetch(self, query, max_results=20):
        self.last_query = query
        return list(self.inbox)


def reply(subject, body="APPLY", sender=ME, ts=1):
    return {"id": f"m{ts}{body[:2]}", "subject": "Re: " + subject, "from": sender, "body": body, "ts": ts}


JOB = {"id": "J-0123456789", "title": "RAG Engineer", "company": "Acme", "url": "https://x.example/1",
       "location": "Bangalore", "source": "greenhouse", "family": "rag_search"}
SCORE = {"total": 86.4, "breakdown": {"skills": 90, "role_fit": 80}, "reasons": ["skills: 3/3 covered"]}
PARSED = {"flags": ["visa sponsorship unclear"]}


def test_compose_has_tag_link_flags_and_instructions(tmp_path):
    diff = tmp_path / "r.diff"
    diff.write_text("\n".join(f"+line{i}" for i in range(50)))
    subject, body = compose(JOB, SCORE, {"base": "one_page", "diff_path": str(diff)}, PARSED, "abcdefgh")
    assert subject == "[JobAgent] 86% RAG Engineer @ Acme APPLY-J-0123456789-abcdefgh"
    assert "https://x.example/1" in body and "! visa sponsorship unclear" in body
    assert "+line29" in body and "+line30" not in body and "full diff" in body
    assert body.split()[0] != "APPLY"  # our own mail must never parse as a reply


def test_notify_attaches_existing_pdf_only(tmp_path):
    pdf = tmp_path / "r.pdf"
    pdf.write_bytes(b"x")
    mb = FakeMailbox()
    n = Notifier(mb, ME)
    n.notify(JOB, SCORE, {"base": "one_page", "pdf_path": str(pdf)}, PARSED, "abcdefgh")
    n.notify(JOB, SCORE, {"base": "one_page", "pdf_path": str(tmp_path / "missing.pdf")}, PARSED, "abcdefgh")
    assert mb.sent[0]["to"] == ME and mb.sent[0]["attachments"] == [str(pdf)] and mb.sent[1]["attachments"] == []


def test_poll_replies_filters_and_skip_wins():
    mb = FakeMailbox()
    sub = f"[JobAgent] 86% T @ C {subject_tag('J-0123456789', 'abcdefgh')}"
    other = f"[JobAgent] 90% T @ C {subject_tag('J-9999999999', 'zzzzzzzz')}"
    mb.inbox = [reply(sub, "APPLY", ts=1), reply(sub, "skip", ts=2), reply(other, "APPLY", ts=3),
                reply(other, "APPLY", sender="evil@example.com", ts=4), reply(sub, "thanks", ts=5)]
    out = Notifier(mb, ME).poll_replies()
    assert [(r["job_id"], r["decision"]) for r in out] == [("J-0123456789", "SKIP"), ("J-9999999999", "APPLY")]
    assert ME in mb.last_query and "newer_than" in mb.last_query


# ---- end to end: discovery -> email -> reply -> NEEDS_MANUAL ----
def build(tmp_path, resume_dir):
    profile = {**P, "sources": ["greenhouse"], "boards": {"greenhouse": ["acme"]}}
    mb = FakeMailbox()
    llm = lambda system, prompt: good_answer() if "tailor a resume" in system else {"score": 95, "reason": "ok"}  # noqa: E731
    agents = build_agents(profile, model=llm_model(llm), fact_bank=RICH, mailbox=mb, my_address=ME, fetch=fake_fetch,
                          env={}, resume_dir=resume_dir, out_dir=tmp_path / "out", compile_fn=fake_compile)
    conn = db.connect(":memory:")
    return conn, mb, Orchestrator(conn, agents, profile, SECRET)


def test_full_approval_flow(tmp_path, resume_dir):
    conn, mb, orch = build(tmp_path, resume_dir)
    orch.run_discovery()
    assert len(mb.sent) == 1
    job_id = db.jobs_with_status(conn, Status.AWAITING_APPROVAL)[0]["id"]
    assert job_id in mb.sent[0]["subject"] and mb.sent[0]["attachments"]
    # you reply APPLY with the right tag
    mb.inbox = [reply(mb.sent[0]["subject"], "APPLY\n\n> quoted")]
    events = orch.process_replies()
    job = db.get_job(conn, job_id)
    assert job["status"] == "NEEDS_MANUAL"
    assert "apply yourself at https://gh.example/1" in events[-1]["note"]
    # the same reply read again is ignored: the job is no longer awaiting approval
    assert [e["note"] for e in orch.process_replies()] == ["ignored: job not awaiting approval"]


def test_forged_token_and_skip(tmp_path, resume_dir):
    conn, mb, orch = build(tmp_path, resume_dir)
    orch.run_discovery()
    job_id = db.jobs_with_status(conn, Status.AWAITING_APPROVAL)[0]["id"]
    forged = f"[JobAgent] 1% T @ C {subject_tag(job_id, 'aaaaaaaa')}"
    mb.inbox = [reply(forged)]
    assert orch.process_replies()[0]["note"] == "ignored: invalid token"
    assert db.get_status(conn, job_id) == Status.AWAITING_APPROVAL
    mb.inbox = [reply(f"[JobAgent] x {subject_tag(job_id, make_token(job_id, SECRET))}", "SKIP")]
    orch.process_replies()
    assert db.get_status(conn, job_id) == Status.CLOSED


def test_nothing_applies_without_reply(tmp_path, resume_dir):
    conn, mb, orch = build(tmp_path, resume_dir)
    orch.run_discovery()
    assert db.get_application(conn, db.jobs_with_status(conn, Status.AWAITING_APPROVAL)[0]["id"]) is None
