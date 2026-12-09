import datetime as dt
import pytest

from jobagent import db
from jobagent.agents.stubs import StubAgents
from jobagent.agents.notifier.approvals import parse_reply
from jobagent.config import ConfigError, load_profile, resume_base_for, validate_profile
from jobagent.factbank import FactBankError, claim_check, load_fact_bank
from jobagent.orchestrator import Guardrail, Orchestrator
from jobagent.resume_build import compile_latex, resume_diff
from jobagent.statuses import Status
from jobagent.tokens import make_token, subject_tag, verify

SECRET = "test-secret"
ME = "me@example.com"


def make(dry_run=False):
    conn = db.connect(":memory:")
    agents = StubAgents()
    return conn, agents, Orchestrator(conn, agents, load_profile(), SECRET, dry_run=dry_run)


def by_title(conn, title):
    return next(j for s in Status for j in db.jobs_with_status(conn, s) if j["title"] == title)


# ---- config ----
def test_profile_loads_and_maps_resume_base():
    p = load_profile()
    assert 0 < p["scoring"]["threshold"] <= 100  # user-tunable, so only check it is sane
    assert resume_base_for(p, "data_science") == "two_page"
    assert resume_base_for(p, "agentic") == "one_page"


def test_profile_rejects_bad_weights():
    p = load_profile()
    p["scoring"]["weights"]["skills"] = 0.9
    with pytest.raises(ConfigError):
        validate_profile(p)


# ---- db ----
def test_dedupe_and_job_id_stable():
    conn = db.connect(":memory:")
    job = {"url": "https://x.com/job/1?utm=a#top", "title": "T", "company": "C"}
    a, created_a = db.upsert_new_job(conn, job)
    b, created_b = db.upsert_new_job(conn, {**job, "url": "https://x.com/job/1/"})
    assert a == b and created_a and not created_b


def test_invalid_transition_rejected():
    conn = db.connect(":memory:")
    job_id, _ = db.upsert_new_job(conn, {"url": "https://x.com/2", "title": "T", "company": "C"})
    with pytest.raises(db.InvalidTransition):
        db.set_status(conn, job_id, Status.APPLIED)


# ---- tokens and replies ----
def test_token_roundtrip_and_tamper():
    t = make_token("J-0123456789", SECRET)
    assert verify("J-0123456789", t, SECRET)
    assert not verify("J-0123456780", t, SECRET)
    assert not verify("J-0123456789", t, "other")


def test_parse_reply_cases():
    tag = subject_tag("J-0123456789", "abcdefgh")
    subj = f"Re: [JobAgent] 86% {tag}"
    ok = parse_reply(subj, "APPLY\n\n> Reply APPLY or SKIP", f"Me <{ME}>", ME)
    assert ok == {"job_id": "J-0123456789", "token": "abcdefgh", "decision": "APPLY"}
    assert parse_reply(subj, "skip please", ME, ME)["decision"] == "SKIP"
    assert parse_reply(subj, "APPLY", "evil@example.com", ME) is None      # wrong sender
    assert parse_reply("Re: hello", "APPLY", ME, ME) is None                 # no tag
    assert parse_reply(subj, "> APPLY (quoted only)", ME, ME) is None        # only quoted text
    assert parse_reply(subj, "maybe later", ME, ME) is None                  # no clear decision


# ---- orchestrator end to end ----
def test_discovery_routes_all_four_scenarios():
    conn, agents, orch = make()
    orch.run_discovery()
    assert db.get_status(conn, by_title(conn, "Senior Generative AI Engineer")["id"]) == Status.AWAITING_APPROVAL
    assert by_title(conn, "Data Scientist")["status"] == "LOW_MATCH"
    assert by_title(conn, "RAG Engineer")["status"] == "AWAITING_APPROVAL"
    assert by_title(conn, "Staff AI Engineer")["status"] == "FILTERED"
    assert len(agents.sent_emails) == 2            # only the two >= 80 got an email
    assert agents.applied_calls == []              # nothing applied before approval
    # data science role used the two-page resume
    ds = by_title(conn, "Data Scientist")
    assert db.get_resume(conn, ds["id"])["base"] == "two_page"


def test_second_run_is_idempotent():
    conn, agents, orch = make()
    orch.run_discovery()
    before = len(agents.sent_emails)
    orch.run_discovery()
    assert len(agents.sent_emails) == before


def test_apply_reply_full_path_and_inbox():
    conn, agents, orch = make()
    orch.run_discovery()
    northwind = by_title(conn, "Senior Generative AI Engineer")["id"]
    delft = by_title(conn, "RAG Engineer")["id"]
    for jid in (northwind, delft):
        agents.pending_replies.append({"job_id": jid, "token": make_token(jid, SECRET), "decision": "APPLY"})
    orch.process_replies()
    assert db.get_status(conn, northwind) == Status.APPLIED
    assert db.get_status(conn, delft) == Status.NEEDS_MANUAL      # CAPTCHA fixture
    alerts = orch.run_inbox_monitor()
    assert [a["label"] for a in alerts] == ["interview"]
    assert db.get_status(conn, northwind) == Status.RESPONDED
    assert orch.run_inbox_monitor() == []                          # same email not processed twice


def test_skip_closes_job():
    conn, agents, orch = make()
    orch.run_discovery()
    jid = by_title(conn, "RAG Engineer")["id"]
    agents.pending_replies.append({"job_id": jid, "token": make_token(jid, SECRET), "decision": "SKIP"})
    orch.process_replies()
    assert db.get_status(conn, jid) == Status.CLOSED
    assert agents.applied_calls == []


def test_bad_token_and_unknown_job_ignored():
    conn, agents, orch = make()
    orch.run_discovery()
    jid = by_title(conn, "RAG Engineer")["id"]
    agents.pending_replies += [
        {"job_id": jid, "token": "wrongtok", "decision": "APPLY"},
        {"job_id": "J-ffffffffff", "token": "x", "decision": "APPLY"},
    ]
    orch.process_replies()
    assert db.get_status(conn, jid) == Status.AWAITING_APPROVAL
    assert agents.applied_calls == []


def test_dry_run_never_submits():
    conn, agents, orch = make(dry_run=True)
    orch.run_discovery()
    jid = by_title(conn, "Senior Generative AI Engineer")["id"]
    agents.pending_replies.append({"job_id": jid, "token": make_token(jid, SECRET), "decision": "APPLY"})
    orch.process_replies()
    assert db.get_status(conn, jid) == Status.NEEDS_MANUAL
    assert db.get_application(conn, jid)["dry_run"] == 1


def test_cannot_apply_without_recorded_approval():
    conn, agents, orch = make()
    orch.run_discovery()
    jid = by_title(conn, "RAG Engineer")["id"]
    db.set_status(conn, jid, Status.APPROVED)       # forced without a recorded APPLY decision
    with pytest.raises(Guardrail):
        orch.advance(jid)
    assert agents.applied_calls == []


def test_agent_failure_retries_then_errors():
    conn, agents, orch = make()
    calls = {"n": 0}

    def boom(job):
        calls["n"] += 1
        raise RuntimeError("fetch failed")

    agents.parse = boom
    orch.run_discovery()
    assert calls["n"] == 3 * 3                       # 3 attempts each for the 3 jobs that reach the parser
    assert by_title(conn, "Data Scientist")["status"] == "ERROR"


def test_stale_approvals_close():
    conn, agents, orch = make()
    orch.run_discovery()
    later = dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=73)
    closed = orch.close_stale(now=later)
    assert len(closed) == 2
    assert all(db.get_status(conn, j) == Status.CLOSED for j in closed)


# ---- fact bank ----
def test_fact_bank_and_claim_check(tmp_path):
    p = tmp_path / "fb.yaml"
    p.write_text("facts:\n  - {id: a1, source: X, text: did a thing}\n  - {id: a2, source: Y, text: did another}\n")
    bank = load_fact_bank(p)
    claims = [{"text": "ok", "fact_ids": ["a1"]}, {"text": "invented", "fact_ids": ["zz"]}, {"text": "uncited"}]
    bad = claim_check(claims, bank)
    assert [c["text"] for c in bad] == ["invented", "uncited"]
    p.write_text("facts:\n  - {id: a1, source: X, text: t}\n  - {id: a1, source: X, text: t}\n")
    with pytest.raises(FactBankError):
        load_fact_bank(p)


def test_example_fact_bank_loads():
    assert len(load_fact_bank("data/fact_bank.example.yaml")) == 4


# ---- resume build ----
TEX = r"""\documentclass{article}
\begin{document}
Hello resume
\end{document}
"""


def test_compile_and_diff(tmp_path):
    tex = tmp_path / "r.tex"
    tex.write_text(TEX)
    pdf = compile_latex(tex, tmp_path / "out")
    assert pdf.exists() and pdf.stat().st_size > 1000
    d = resume_diff(TEX, TEX.replace("Hello resume", "Hello tailored resume"))
    assert "-Hello resume" in d and "+Hello tailored resume" in d
