import datetime as dt

import pytest

from jobagent import db
from jobagent.agents.applier import Applier, detect_ats, load_applicant
from jobagent.agents.applier.applicant import ApplicantError
from jobagent.agents.applier.applier import apply_url
from jobagent.agents.applier.form import plan
from jobagent.agents.inbox_monitor import InboxMonitor, classify
from jobagent.agents.registry import build_agents
from jobagent.orchestrator import Orchestrator
from jobagent.statuses import Status
from tests.test_phase2 import fake_fetch
from tests.test_phase3 import RICH, fake_compile, good_answer, llm_model, resume_dir  # noqa: F401
from tests.test_phase4 import ME, SECRET, FakeMailbox, reply

APPLICANT = {"first_name": "Asha", "last_name": "Rao", "email": "asha@example.com", "phone": "+91 99999",
             "location": "Bangalore, India", "linkedin": "https://linkedin.com/in/asha",
             "answers": [{"match": "authori[sz]ed to work", "answer": "Yes"},
                         {"match": "sponsorship", "answer": "No"}]}


def F(label, type="text", required=True, options=(), sel=None):
    return {"sel": sel or f"#{label[:4]}", "label": label, "type": type, "required": required,
            "options": list(options), "choices": [f"r{i}" for i, _ in enumerate(options)] if type == "radio" else []}


# ---- form planning ----
def test_plan_fills_contact_fields_and_resume():
    fields = [F("First Name *"), F("Last Name *"), F("Email *"), F("Phone"), F("LinkedIn Profile", required=False),
              F("Resume/CV", "file"), F("Cover Letter", "file", required=False)]
    actions, unanswered = plan(fields, APPLICANT, "/tmp/r.pdf")
    assert unanswered == []
    assert {a["field"]["label"]: a["value"] for a in actions} == {
        "First Name *": "Asha", "Last Name *": "Rao", "Email *": "asha@example.com", "Phone": "+91 99999",
        "LinkedIn Profile": "https://linkedin.com/in/asha", "Resume/CV": "/tmp/r.pdf"}


def test_plan_user_answers_options_and_decline_on_demographics():
    fields = [F("Are you legally authorized to work in India?", "select", options=["Select...", "Yes", "No"]),
              F("Will you require visa sponsorship?", "radio", options=["Yes", "No"]),
              F("Gender", "select", options=["Male", "Female", "Decline to self identify"])]
    actions, unanswered = plan(fields, APPLICANT, "x")
    assert unanswered == []
    assert [(a["op"], a["value"]) for a in actions] == [("choose", "Yes"), ("choose", "No"), ("choose", "Decline to self identify")]


def test_plan_never_guesses_required_unknowns():
    fields = [F("Why do you want to work here?", "textarea"), F("Expected salary", required=False),
              F("Notice period", "select", options=["15 days", "30 days"])]
    actions, unanswered = plan(fields, {**APPLICANT, "answers": [{"match": "notice", "answer": "60 days"}]}, "x")
    assert actions == []
    assert unanswered == ["Why do you want to work here?", "Notice period (no option matches '60 days')"]


def test_plan_unlabeled_first_file_is_resume():
    actions, _ = plan([F("", "file", sel="#f")], APPLICANT, "/tmp/r.pdf")
    assert actions[0]["op"] == "upload"


def test_load_applicant_validates(tmp_path):
    p = tmp_path / "a.yaml"
    p.write_text("first_name: A\n")
    with pytest.raises(ApplicantError):
        load_applicant(p)


# ---- applier with a fake browser ----
class FakeDriver:
    def __init__(self, fields, captcha=False, confirm=True, boom=None):
        self.f, self.captcha, self.confirm, self.boom = fields, captcha, confirm, boom
        self.log, self.closed = [], False

    def open(self, url): self.log.append(("open", url))
    def fields(self): return self.f
    def has_captcha(self): return self.captcha
    def fill(self, f, v): self.log.append(("fill", f["label"], v))
    def choose(self, f, o): self.log.append(("choose", f["label"], o))
    def check(self, f): self.log.append(("check", f["label"]))
    def upload(self, f, p): self.log.append(("upload", p))
    def screenshot(self, path): self.log.append(("shot",))

    def submit(self):
        if self.boom:
            raise self.boom
        self.log.append(("submit",))

    def confirmed(self): return self.confirm
    def close(self): self.closed = True


GOOD_FIELDS = [F("First Name *"), F("Last Name *"), F("Email *"), F("Resume/CV", "file")]
JOB = {"id": "J-0123456789", "url": "https://boards.greenhouse.io/acme/jobs/1?gh_src=x"}


@pytest.fixture
def pdf(tmp_path):
    p = tmp_path / "r.pdf"
    p.write_bytes(b"x")
    return {"pdf_path": str(p)}


def run(driver, resume, dry_run, job=JOB, tmp_path=None):
    return Applier(APPLICANT, lambda: driver, tmp_path or "data/out_test").apply(job, resume, dry_run)


def test_detect_and_urls():
    assert detect_ats("https://job-boards.greenhouse.io/a/jobs/1") == "greenhouse"
    assert detect_ats("https://jobs.lever.co/a/uuid") == "lever" and detect_ats("https://x.com") is None
    assert apply_url("https://jobs.lever.co/a/uuid?lever-source=x", "lever") == "https://jobs.lever.co/a/uuid/apply"


def test_dry_run_fills_but_never_submits(pdf, tmp_path):
    d = FakeDriver(GOOD_FIELDS)
    out = run(d, pdf, True, tmp_path=tmp_path)
    assert out["outcome"] == "DRY_RUN" and ("submit",) not in d.log and ("shot",) in d.log and d.closed
    assert ("fill", "First Name *", "Asha") in d.log and ("upload", pdf["pdf_path"]) in d.log


def test_live_submit_confirmed(pdf, tmp_path):
    d = FakeDriver(GOOD_FIELDS)
    assert run(d, pdf, False, tmp_path=tmp_path)["outcome"] == "APPLIED" and ("submit",) in d.log


def test_submit_without_confirmation_warns_it_may_have_gone_through(pdf, tmp_path):
    out = run(FakeDriver(GOOD_FIELDS, confirm=False), pdf, False, tmp_path=tmp_path)
    assert out["outcome"] == "NEEDS_MANUAL" and "MAY have been submitted" in out["note"]


def test_error_after_submit_never_raises(pdf, tmp_path):
    out = run(FakeDriver(GOOD_FIELDS, boom=RuntimeError("net")), pdf, False, tmp_path=tmp_path)
    assert out["outcome"] == "NEEDS_MANUAL" and "MAY have been submitted" in out["note"]


@pytest.mark.parametrize("driver,needle", [
    (FakeDriver(GOOD_FIELDS, captcha=True), "CAPTCHA"),
    (FakeDriver([]), "no application form"),
    (FakeDriver(GOOD_FIELDS + [F("Describe a project", "textarea")]), "needs your answers"),
])
def test_hand_back_cases_do_not_fill_or_submit(driver, needle, pdf, tmp_path):
    out = run(driver, pdf, False, tmp_path=tmp_path)
    assert out["outcome"] == "NEEDS_MANUAL" and needle in out["note"]
    assert not any(e[0] in ("submit", "fill") for e in driver.log) and driver.closed


def test_unsupported_site_and_missing_pdf(tmp_path):
    assert "no automation" in run(FakeDriver([]), {"pdf_path": "x"}, False, {"id": "J", "url": "https://x.com/j"})["note"]
    assert "PDF missing" in run(FakeDriver(GOOD_FIELDS), {"pdf_path": str(tmp_path / "no.pdf")}, False)["note"]


# ---- inbox monitor ----
@pytest.mark.parametrize("subject,body,label", [
    ("Interview invitation", "Please share your availability", "interview"),
    ("Your application", "Unfortunately we are not moving forward. We enjoyed the interview.", "rejection"),
    ("Next step: coding challenge", "HackerRank link", "assessment"),
    ("Thanks for applying to Acme", "We received your application.", None)])
def test_classify(subject, body, label):
    assert classify(subject, body) == label


def applied_job(company="Acme Inc.", when=None):
    when = when or dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=1)
    return {"id": "J-1", "company": company, "updated_at": when.isoformat(timespec="seconds")}


def msg(subject, body="", sender="Acme Recruiting <jobs@acme.com>", ts=None, id="g1"):
    return {"id": id, "subject": subject, "from": sender, "body": body,
            "ts": ts or int(dt.datetime.now(dt.timezone.utc).timestamp() * 1000)}


def test_monitor_matches_company_ignores_acks_old_mail_and_other_companies():
    mb = FakeMailbox()
    old = int((dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=5)).timestamp() * 1000)
    mb.inbox = [msg("Thanks for applying", "received", id="ack"), msg("Interview invite", id="old", ts=old),
                msg("Interview", sender="Other Corp <x@other.com>", id="other"),
                msg("Unfortunately", "not moving forward", id="rej"), msg("Interview invitation", id="int")]
    events = InboxMonitor(mb, ME).monitor([applied_job()])
    assert [(e["gmail_id"], e["label"]) for e in events] == [("int", "interview")]  # one event, most important wins


def test_monitor_short_company_name_never_matches():
    mb = FakeMailbox()
    mb.inbox = [msg("Interview", sender="Ab <a@b.com>")]
    assert InboxMonitor(mb, ME).monitor([applied_job("Ab")]) == []


# ---- end to end: approve -> apply (dry run and live) -> interview alert ----
def build(tmp_path, resume_dir, driver, dry_run, auto=0, cap=30):
    from jobagent.config import load_profile
    base = load_profile()
    profile = {**base, "sources": ["greenhouse"], "boards": {"greenhouse": ["acme"]},
               "approval": {**base["approval"], "auto_apply_threshold": auto, "max_applies_per_day": cap}}
    mb = FakeMailbox()
    llm = lambda s, p: good_answer() if "tailor a resume" in s else {"score": 95, "reason": "ok"}  # noqa: E731
    agents = build_agents(profile, model=llm_model(llm), fact_bank=RICH, mailbox=mb, my_address=ME,
                          applicant=APPLICANT, driver_factory=lambda: driver, fetch=fake_fetch, env={},
                          resume_dir=resume_dir, out_dir=tmp_path / "out", compile_fn=fake_compile)
    conn = db.connect(":memory:")
    return conn, mb, agents, Orchestrator(conn, agents, profile, SECRET, dry_run=dry_run)


def fake_pdf_driver(tmp_path):
    return FakeDriver(GOOD_FIELDS)


def test_end_to_end_dry_run_then_live(tmp_path, resume_dir, monkeypatch):
    import re
    from jobagent.agents.applier import applier as applier_mod
    monkeypatch.setitem(applier_mod.ATS_HOSTS, "greenhouse", re.compile(r"gh\.example"))
    for dry_run, expect_status in ((True, "NEEDS_MANUAL"), (False, "APPLIED")):
        d = FakeDriver(GOOD_FIELDS)
        conn, mb, agents, orch = build(tmp_path / str(dry_run), resume_dir, d, dry_run)
        orch.run_discovery()
        # the approval email carried a real PDF path; make the tailored resume exist for the applier
        job_id = db.jobs_with_status(conn, Status.AWAITING_APPROVAL)[0]["id"]
        assert ("submit",) not in d.log
        mb.inbox = [reply(mb.sent[0]["subject"], "APPLY")]
        orch.process_replies()
        assert db.get_status(conn, job_id).value == expect_status
        assert any(e[0] == "fill" for e in d.log) and (("submit",) in d.log) is (not dry_run)
        if not dry_run:  # an interview email arrives
            mb.inbox = [msg("Interview invitation", "availability?", sender="Acme <hr@acme.com>")]
            alerts = orch.run_inbox_monitor()
            assert [a["label"] for a in alerts] == ["interview"]
            assert db.get_status(conn, job_id) == Status.RESPONDED
            # the alerter agent emailed you as part of the same run
            assert mb.sent[-1]["subject"].startswith("[JobAgent] ALERT interview")


def test_pdf_as_is_mode_uses_uploaded_pdf_untailored(tmp_path):
    from jobagent.agents.resume_tailor.pdf_resume import PdfResume

    pdf = tmp_path / "me.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    out = PdfResume(pdf).tailor({"id": "j1"}, {})
    assert out["pdf_path"] == str(pdf) and out["diff_path"] is None and out["claims"] == []
    with pytest.raises(FileNotFoundError):
        PdfResume(tmp_path / "missing.pdf").tailor({"id": "j1"}, {})


def _auto_run(tmp_path, resume_dir, monkeypatch, dry_run, auto, cap=30):
    import re
    from jobagent.agents.applier import applier as applier_mod
    monkeypatch.setitem(applier_mod.ATS_HOSTS, "greenhouse", re.compile(r"gh\.example"))
    d = FakeDriver(GOOD_FIELDS)
    conn, mb, agents, orch = build(tmp_path, resume_dir, d, dry_run, auto=auto, cap=cap)
    orch.run_discovery()
    return conn, mb, d


def test_auto_apply_above_threshold_needs_no_reply(tmp_path, resume_dir, monkeypatch):
    conn, mb, d = _auto_run(tmp_path, resume_dir, monkeypatch, dry_run=False, auto=75)
    assert db.jobs_with_status(conn, Status.APPLIED) and ("submit",) in d.log
    assert mb.sent == []  # no approval email: it applied on its own


def test_below_auto_threshold_still_asks_you(tmp_path, resume_dir, monkeypatch):
    conn, mb, d = _auto_run(tmp_path, resume_dir, monkeypatch, dry_run=False, auto=99)  # score is 95
    assert db.jobs_with_status(conn, Status.AWAITING_APPROVAL) and len(mb.sent) == 1 and ("submit",) not in d.log


def test_daily_cap_stops_auto_apply(tmp_path, resume_dir, monkeypatch):
    conn, mb, d = _auto_run(tmp_path, resume_dir, monkeypatch, dry_run=False, auto=75, cap=0)
    assert not db.jobs_with_status(conn, Status.APPLIED) and ("submit",) not in d.log
    assert db.jobs_with_status(conn, Status.AWAITING_APPROVAL)  # falls back to asking you


def test_daily_report_lists_applied_jobs_with_match_percent(tmp_path, resume_dir, monkeypatch):
    from jobagent.report import build_report, day_start_utc
    conn, mb, d = _auto_run(tmp_path, resume_dir, monkeypatch, dry_run=False, auto=75)
    subject, body = build_report(conn, day_start_utc())
    assert subject == "[JobAgent] Daily summary: 1 applied"
    assert "APPLIED (match %):" in body and "87%" in body
