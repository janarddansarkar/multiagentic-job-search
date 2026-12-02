import asyncio

from google.adk.agents import BaseAgent, LlmAgent
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types

from jobagent import db
from jobagent.agents.registry import build_agents, wrap_impl
from jobagent.agents.stubs import StubAgents
from jobagent.config import load_profile
from jobagent.orchestrator import Orchestrator
from jobagent.statuses import Status


def test_every_agent_is_an_adk_agent_and_a_child_of_the_orchestrator():
    orch = Orchestrator(db.connect(":memory:"), StubAgents(), load_profile(), "s")
    assert isinstance(orch, BaseAgent) and orch.name == "orchestrator"
    names = {a.name for a in orch.sub_agents}
    assert names == {"job_search", "jd_parser", "resume_tailor", "match_scorer", "notifier", "reply_poller",
                     "applier", "inbox_monitor"}
    assert all(isinstance(a, BaseAgent) and a.parent_agent is orch for a in orch.sub_agents)


def test_real_llm_agents_contain_adk_llmagents():
    from tests.test_phase3 import BANK, llm_model
    agents = build_agents(load_profile(), model=llm_model(lambda s, p: {}), fact_bank=BANK)
    for name, inner in (("resume_tailor", "tailor_llm"), ("match_scorer", "role_fit_llm")):
        child = agents[name].sub_agents[0]
        assert isinstance(child, LlmAgent) and child.name == inner and child.output_schema is not None


def test_discovery_runs_through_an_adk_runner_and_streams_events():
    conn = db.connect(":memory:")
    orch = Orchestrator(conn, StubAgents(), load_profile(), "s", dry_run=True)

    async def go():
        svc = InMemorySessionService()
        await svc.create_session(app_name="jobagent", user_id="u", session_id="s1", state={"task": "discovery"})
        runner = Runner(agent=orch, app_name="jobagent", session_service=svc)
        authors, texts = set(), []
        async for ev in runner.run_async(user_id="u", session_id="s1",
                                         new_message=types.Content(role="user", parts=[types.Part(text="run")])):
            authors.add(ev.author)
            if ev.content and ev.content.parts and ev.content.parts[0].text:
                texts.append(ev.content.parts[0].text)
        return authors, texts

    authors, texts = asyncio.run(go())
    assert {"orchestrator", "job_search", "jd_parser", "resume_tailor", "match_scorer", "notifier"} <= authors
    assert texts[-1].startswith("task=discovery")
    assert db.jobs_with_status(conn, Status.AWAITING_APPROVAL)


def test_orchestrator_can_run_several_tasks_in_a_row():
    conn = db.connect(":memory:")
    orch = Orchestrator(conn, StubAgents(), load_profile(), "s")
    orch.run_discovery()
    assert orch.run_discovery() == []          # second run: everything deduped
    assert orch.run_inbox_monitor() == []      # nothing applied yet
