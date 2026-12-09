"""Builds the dict of ADK agents the orchestrator drives. Keys are the agents' names.

build_agents() assembles the real agents for whatever is configured; wrap_impl() wraps any object that has the
old agent methods (the fixture-based StubAgents) in the same ADK CodeAgents, for the demo and tests.
"""
from .applier import Applier, ApplierAgent, ManualApplier
from .base import CodeAgent
from .inbox_monitor import InboxMonitor, InboxMonitorAgent
from .jd_parser import JDParser, JDParserAgent
from .job_search import JobSearcher, JobSearchAgent
from .job_search.sources import http_get_json
from .match_scorer import MatchScorer, MatchScorerAgent
from .notifier import AlertAgent, Notifier, NotifierAgent, ReplyPollerAgent
from .resume_tailor import ResumeTailor, ResumeTailorAgent
from .resume_tailor.pdf_resume import PdfResume

# agent name -> (impl method, description)
LEGACY = {"job_search": "search", "jd_parser": "parse", "resume_tailor": "tailor", "match_scorer": "score",
          "notifier": "notify", "reply_poller": "poll_replies", "applier": "apply", "inbox_monitor": "monitor"}


def wrap_impl(impl) -> dict:
    return {name: CodeAgent(name=name, impl=impl, method=method)
            for name, method in LEGACY.items() if hasattr(impl, method)}


def build_agents(profile: dict, *, model=None, fact_bank=None, mailbox=None, my_address=None, applicant=None,
                 driver_factory=None, fetch=None, env=None, resume_dir="resume", out_dir="data/out",
                 compile_fn=None, resume_pdf=None) -> dict:
    agents = {
        "job_search": JobSearchAgent(JobSearcher(profile, fetch or http_get_json, env)),
        "jd_parser": JDParserAgent(JDParser(profile)),
    }
    if model is not None and fact_bank is not None:
        kw = {"compile_fn": compile_fn} if compile_fn else {}
        if resume_pdf:  # PDF-as-is mode: skip tailoring, attach the uploaded PDF to every application
            agents["resume_tailor"] = CodeAgent(name="resume_tailor", impl=PdfResume(resume_pdf), method="tailor")
        else:
            agents["resume_tailor"] = ResumeTailorAgent(ResumeTailor(profile, fact_bank, resume_dir, out_dir, **kw), model)
        agents["match_scorer"] = MatchScorerAgent(MatchScorer(profile, fact_bank), model)
    if mailbox is not None:
        notifier = Notifier(mailbox, my_address)
        agents.update(notifier=NotifierAgent(notifier), reply_poller=ReplyPollerAgent(notifier),
                      alerter=AlertAgent(notifier))
        agents["applier"] = ApplierAgent(ManualApplier())
        if applicant is not None and driver_factory is not None:
            agents["applier"] = ApplierAgent(Applier(applicant, driver_factory, out_dir))
            agents["inbox_monitor"] = InboxMonitorAgent(InboxMonitor(mailbox, my_address))
    return agents
