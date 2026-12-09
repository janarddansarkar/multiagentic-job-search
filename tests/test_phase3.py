import asyncio

import pytest

from jobagent import db
from jobagent.agents.match_scorer import MatchScorer, MatchScorerAgent
from jobagent.agents.registry import build_agents
from jobagent.agents.resume_tailor import ResumeTailor, ResumeTailorAgent
from jobagent.agents.resume_tailor.latex import apply_blocks, escape, parse_blocks
from jobagent.config import load_profile
from jobagent.llm import CallableLlm
from jobagent.orchestrator import Orchestrator
from jobagent.resume_build import CompileError
from jobagent.statuses import Status
from tests.test_phase2 import AI_JD, fake_fetch

P = load_profile()
BANK = {
    "exl-1": {"id": "exl-1", "source": "EXL", "text": "Built LangGraph agent workflows cutting review time 40%",
              "skills": ["langgraph", "agents", "python"], "notes": "own role"},
    "cs-1": {"id": "cs-1", "source": "Costrategix", "text": "Built SQL feature pipelines", "skills": ["sql"]},
}
RICH = {**BANK, "rag-1": {"id": "rag-1", "source": "Personal", "text": "Built a RAG assistant",
                          "skills": ["rag", "llm", "python", "langgraph", "agents", "vector database", "langchain"]}}
MASTER = (r"\begin{document}" "\nKeep me\n%%TAILOR summary paragraph\nold summary\n%%END\n"
          "%%TAILOR exl bullets max=2\n\\item old\n%%END\n" r"\end{document}" "\n")
JOB = {"id": "J-1", "title": "Generative AI Engineer", "company": "Acme", "family": "generative_ai"}
PARSED = {"must_haves": ["python", "rag", "langgraph"], "nice_to_have": ["sql"], "summary": "s", "years_required": 5}


def blocks(**by_id):
    return {"blocks": [{"id": k, "items": v} for k, v in by_id.items()]}


def good_answer():
    return blocks(summary=[{"text": "LLM engineer & agent builder", "fact_ids": ["exl-1"]}],
                  exl=[{"text": "Built LangGraph agents, 40% faster review", "fact_ids": ["exl-1"]}])


def llm_model(fn):
    return CallableLlm(fn=fn)


def run_agent(agent, **state):
    """Run one ADK agent as the root of a Runner and return the final session state."""
    from google.adk.runners import Runner
    from google.adk.sessions import InMemorySessionService
    from google.genai import types

    async def go():
        svc = InMemorySessionService()
        sess = await svc.create_session(app_name="jobagent", user_id="u", session_id="s", state=state)
        runner = Runner(agent=agent, app_name="jobagent", session_service=svc)
        async for _ in runner.run_async(user_id="u", session_id="s", new_message=types.Content(
                role="user", parts=[types.Part(text="go")])):
            pass
        return (await svc.get_session(app_name="jobagent", user_id="u", session_id="s")).state

    return asyncio.run(go())


def tailor_agent(tmp_path, resume_dir, llm, **kw):
    tailorer = ResumeTailor(P, BANK, resume_dir, tmp_path / "out", compile_fn=fake_compile, **kw)
    return ResumeTailorAgent(tailorer, llm_model(llm))


def tailor(tmp_path, resume_dir, llm, job=None, **kw):
    state = run_agent(tailor_agent(tmp_path, resume_dir, llm, **kw), resume_tailor_input=[job or JOB, PARSED])
    return state["resume_tailor_output"]


def fake_compile(tex_path, out_dir):
    pdf = out_dir / "resume.pdf"
    pdf.write_bytes(b"%PDF fake")
    return pdf


@pytest.fixture
def resume_dir(tmp_path):
    d = tmp_path / "resume"
    d.mkdir()
    (d / "resume_1page.tex").write_text(MASTER)
    (d / "resume_2page.tex").write_text(MASTER)
    return d


# ---- latex blocks ----
def test_blocks_parse_and_apply_leave_rest_untouched():
    blocks = parse_blocks(MASTER)
    assert [(b.id, b.kind, b.max_items) for b in blocks] == [("summary", "paragraph", 99), ("exl", "bullets", 2)]
    out = apply_blocks(MASTER, {"exl": ["a_b & 5%"]})
    assert "Keep me" in out and "old summary" in out and r"\item a\_b \& 5\%" in out and "\\item old" not in out


def test_escape():
    assert escape(r"R&D 100% #1 $x_y") == r"R\&D 100\% \#1 \$x\_y"


# ---- tailor ----
def test_tailor_writes_pdf_diff_and_claims(tmp_path, resume_dir):
    out = tailor(tmp_path, resume_dir, lambda s, p: good_answer())
    assert out["base"] == "one_page" and len(out["claims"]) == 2 and not out["dropped"]
    tex = (tmp_path / "out/J-1/resume.tex").read_text()
    assert r"LLM engineer \& agent builder" in tex and "Keep me" in tex
    assert "+" in (tmp_path / "out/J-1/resume.diff").read_text()


def test_tailor_retries_with_feedback_on_invented_fact(tmp_path, resume_dir):
    calls = []

    def llm(system, prompt):
        calls.append(system)  # the ADK instruction carries the task prompt and any feedback
        if len(calls) == 1:
            return blocks(exl=[{"text": "Led a team of 50", "fact_ids": ["nope"]}])
        return good_answer()

    out = tailor(tmp_path, resume_dir, llm)
    assert len(calls) == 2 and "unknown fact ids" in calls[1] and not out["dropped"]


def test_tailor_rejects_numbers_not_in_cited_facts_and_drops_after_last_attempt(tmp_path, resume_dir):
    bad = blocks(exl=[{"text": "Cut cost by 90%", "fact_ids": ["exl-1"]}])
    out = tailor(tmp_path, resume_dir, lambda s, p: bad)
    assert out["claims"] == [] and "numbers not in the cited facts" in out["dropped"][0]
    assert "\\item old" in (tmp_path / "out/J-1/resume.tex").read_text()  # master lines kept


def test_tailor_requires_blocks_and_master(tmp_path, resume_dir):
    (resume_dir / "resume_1page.tex").write_text("no blocks here")
    with pytest.raises(ValueError):
        tailor(tmp_path, resume_dir, lambda s, p: blocks())
    (resume_dir / "resume_1page.tex").unlink()
    with pytest.raises(FileNotFoundError):
        tailor(tmp_path, resume_dir, lambda s, p: blocks())


def test_one_page_overflow_fails(tmp_path, resume_dir, monkeypatch):
    monkeypatch.setattr("jobagent.agents.resume_tailor.tailor.pdf_pages", lambda p: 2)
    with pytest.raises(CompileError):
        tailor(tmp_path, resume_dir, lambda s, p: good_answer())


def test_data_science_uses_two_page_base(tmp_path, resume_dir):
    out = tailor(tmp_path, resume_dir, lambda s, p: good_answer(), job={**JOB, "family": "data_science"})
    assert out["base"] == "two_page"


# ---- scorer ----
def rf(score):
    return {"score": score, "reason": "fits"}


def test_scorer_weights_and_breakdown():
    out = MatchScorer(P, BANK).score_with(JOB, PARSED, {}, rf(90))
    # python and langgraph are in the bank, rag is not: 2/3 = 66.7
    assert out["breakdown"] == {"skills": 66.7, "experience": 100.0, "role_fit": 90.0, "nice_to_have": 100.0}
    assert out["total"] == pytest.approx(0.4 * 66.7 + 0.2 * 100 + 0.25 * 90 + 0.15 * 100, abs=0.1)
    assert any("missing rag" in r for r in out["reasons"])


def test_scorer_experience_gap_and_neutral_defaults():
    s = MatchScorer(P, BANK)
    assert s.score_with(JOB, {"years_required": 7}, {}, rf(50))["breakdown"]["experience"] == 50.0
    b = s.score_with(JOB, {}, {}, rf(50))["breakdown"]
    assert b["skills"] == 50.0 and b["nice_to_have"] == 50.0 and b["experience"] == 80.0


def test_scorer_clamps_llm_score():
    assert MatchScorer(P, BANK).score_with(JOB, PARSED, {}, rf(250))["breakdown"]["role_fit"] == 100.0


def test_scorer_agent_runs_the_llm_agent_with_structured_output():
    seen = []
    agent = MatchScorerAgent(MatchScorer(P, BANK), llm_model(lambda s, p: seen.append(s) or rf(90)))
    out = run_agent(agent, match_scorer_input=[JOB, PARSED, {}])["match_scorer_output"]
    assert out["breakdown"]["role_fit"] == 90.0 and "Generative AI Engineer at Acme" in seen[0]


# ---- end to end ----
def test_pipeline_parks_good_jobs_in_scored_and_drops_low(tmp_path, resume_dir):
    profile = {**P, "sources": ["greenhouse"], "boards": {"greenhouse": ["acme"]}}

    def llm(system, prompt):
        return good_answer() if "tailor a resume" in system else {"score": 95, "reason": "great"}

    conn = db.connect(":memory:")
    agents = build_agents(profile, model=llm_model(llm), fact_bank=RICH, fetch=fake_fetch, env={},
                          resume_dir=resume_dir, out_dir=tmp_path / "out", compile_fn=fake_compile)
    orch = Orchestrator(conn, agents, profile, "s", stop_after=Status.SCORED)
    orch.run_discovery()
    scored = db.jobs_with_status(conn, Status.SCORED)
    assert [j["title"] for j in scored] == ["Senior Generative AI Engineer"]
    assert db.get_resume(conn, scored[0]["id"])["pdf_path"].endswith("resume.pdf")
    # raise the bar: the same job now becomes LOW_MATCH and no email would be sent
    orch.threshold = 99
    orch.advance(scored[0]["id"])
    assert db.get_status(conn, scored[0]["id"]) == Status.LOW_MATCH


def test_resume_pending_continues_phase2_parked_jobs(tmp_path, resume_dir):
    profile = {**P, "sources": ["greenhouse"], "boards": {"greenhouse": ["acme"]}}
    conn = db.connect(":memory:")
    Orchestrator(conn, build_agents(profile, fetch=fake_fetch, env={}), profile, "s",
                 stop_after=Status.PARSED).run_discovery()
    assert len(db.jobs_with_status(conn, Status.PARSED)) == 1
    llm = lambda system, prompt: good_answer() if "tailor a resume" in system else {"score": 90, "reason": "ok"}  # noqa: E731
    agents = build_agents(profile, model=llm_model(llm), fact_bank=RICH, fetch=fake_fetch, env={},
                          resume_dir=resume_dir, out_dir=tmp_path / "out", compile_fn=fake_compile)
    Orchestrator(conn, agents, profile, "s", stop_after=Status.SCORED).resume_pending()
    assert len(db.jobs_with_status(conn, Status.SCORED)) == 1


def test_scorer_counts_synonyms_but_not_missing_skills():
    from jobagent.agents.match_scorer.scorer import MatchScorer
    bank = {"a": {"id": "a", "source": "x", "text": "Built agentic RAG systems with Generative AI and ChromaDB", "skills": []}}
    ms = MatchScorer(P, bank)
    assert all(ms._has(s) for s in ("llm", "agents", "vector database", "rag"))
    assert not ms._has("go") and not ms._has("kubernetes")
