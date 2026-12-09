"""Builds the ADK orchestrator from what is configured: phase5 (everything), phase4 (no applicant file),
phase3 (no Gmail), phase2 (search and parse only)."""
import logging
import os
from pathlib import Path

from dotenv import load_dotenv

from . import db
from .agents.registry import build_agents
from .config import load_profile
from .factbank import load_fact_bank
from .llm import default_model, llm_ready
from .orchestrator import Orchestrator
from .statuses import Status


def build(profile: dict | None = None, conn=None):
    """Returns (orchestrator, mode) where mode is 'phase2' ... 'phase5'."""
    load_dotenv()
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    profile = profile or load_profile()
    conn = conn or db.connect(os.environ.get("DB_PATH", "data/jobagent.db"))
    secret = os.environ.get("APPROVAL_SECRET", "change-me")
    if secret == "change-me":
        print("warning: APPROVAL_SECRET is still the default; set a long random value in .env")
    bank_path = Path("data/fact_bank.yaml")
    me = os.environ.get("GMAIL_ADDRESS")
    digest = profile.get("delivery", "approval") == "digest"
    if not (bank_path.exists() and llm_ready()):
        print("Phase 2 mode: add data/fact_bank.yaml and a model (GOOGLE_API_KEY, or LLM_PROVIDER=ollama + OLLAMA_MODEL) to also tailor and score.")
        return Orchestrator(conn, build_agents(profile), profile, secret, stop_after=Status.PARSED), "phase2"
    kw = dict(model=default_model(), fact_bank=load_fact_bank(bank_path))
    if digest:  # search, tailor, score, then email you the list. No approvals, no applying.
        if not Path("resume/resume_1page.tex").exists() and Path("resume/uploaded_resume.pdf").exists():
            print("PDF-as-is mode: no resume/resume_1page.tex, so your uploaded PDF is attached untailored.")
            kw["resume_pdf"] = "resume/uploaded_resume.pdf"
        print("Digest mode: jobs above the threshold are emailed to you as a list; nothing is applied automatically.")
        return Orchestrator(conn, build_agents(profile, **kw), profile, secret, stop_after=Status.SCORED), "digest"
    uploaded = Path("resume/uploaded_resume.pdf")
    if not Path("resume/resume_1page.tex").exists() and uploaded.exists():
        print("PDF-as-is mode: no resume/resume_1page.tex, so your uploaded PDF is attached to every application, untailored.")
        kw["resume_pdf"] = str(uploaded)
    if not (me and Path("secrets/credentials.json").exists()):
        print("Phase 3 mode: add GMAIL_ADDRESS and secrets/credentials.json to send approval emails.")
        return Orchestrator(conn, build_agents(profile, **kw), profile, secret, stop_after=Status.SCORED), "phase3"
    from .agents.notifier.mailbox import GmailMailbox

    kw.update(mailbox=GmailMailbox(), my_address=me)
    dry_run = os.environ.get("DRY_RUN", "true").strip().lower() != "false"
    if not Path("data/applicant.yaml").exists():
        print("Phase 4 mode: add data/applicant.yaml to enable the Applier and Inbox Monitor.")
        return Orchestrator(conn, build_agents(profile, **kw), profile, secret, dry_run=True), "phase4"
    from .agents.applier import load_applicant
    from .agents.applier.driver import PlaywrightDriver

    headless = os.environ.get("APPLY_HEADLESS", "true").strip().lower() != "false"
    agents = build_agents(profile, applicant=load_applicant(), driver_factory=lambda: PlaywrightDriver(headless=headless), **kw)
    print("DRY_RUN=true: forms are filled but never submitted." if dry_run
          else "WARNING: DRY_RUN=false. Approved applications WILL be submitted.")
    return Orchestrator(conn, agents, profile, secret, dry_run=dry_run), "phase5"
