import json

import pytest

from jobagent import db
from jobagent.agents.registry import build_agents
from jobagent.config import load_profile
from jobagent.agents.job_search.filters import classify_family, classify_location, prefilter
from jobagent.agents.jd_parser import JDParser
from jobagent.orchestrator import Orchestrator
from jobagent.statuses import Status
from jobagent.text import clean_html

P = load_profile()
# Pin the locations so tests don't depend on whatever targets the user has set in config/search_profile.yaml.
P["locations"] = {
    "india_onsite_or_hybrid": ["Bangalore", "Bengaluru", "Guwahati"],
    "remote": {"allowed": True, "reject_if_restricted_to": ["US"]},
    "abroad": {"countries": ["DE", "NL", "CA", "SG", "AU"], "require_visa_sponsorship": True, "visa_unclear_policy": "flag"},
}
AI_JD = ("We build LLM applications. You will design RAG pipelines and agent workflows with LangGraph, "
         "Python and vector databases. " * 6)


def parse(desc, **job):
    job = {"title": "Generative AI Engineer", "company": "X", "location": "Bangalore", **job}
    return JDParser(P).parse({"raw_json": json.dumps({**job, "description": desc}), "title": job["title"],
                              "company": "X", "location": job["location"]})


# ---- filters ----
@pytest.mark.parametrize("title,family", [
    ("Senior Generative AI Engineer", "generative_ai"), ("Staff AI Engineer", "core_ai_ml"),
    ("Sr. ML Engineer", "core_ai_ml"), ("Senior Data Scientist", "data_science"),
    ("Forward Deployed Engineer, AI", "client_facing"), ("Marketing Manager", None),
    ("Agentic AI Engineer", "agentic")])
def test_family(title, family):
    assert classify_family(title, P) == family


def test_prefilter_excludes_junior_and_us_remote():
    assert prefilter({"title": "Junior LLM Engineer", "location": "Bangalore"}, P)[1] == "title contains 'Junior'"
    _, why = prefilter({"title": "RAG Engineer", "location": "Remote", "candidate_required_location": "USA Only"}, P)
    assert "restricted to US" in why
    assert prefilter({"title": "RAG Engineer", "location": "Remote - Worldwide"}, P)[1] is None


@pytest.mark.parametrize("loc,kind", [
    ("Bengaluru, India", "india"), ("Guwahati", "india"), ("Amsterdam, Netherlands", "abroad"),
    ("Toronto, ON", "abroad"), ("Remote - India", "remote"), ("London, UK", "rejected"),
    ("Mumbai, India", "rejected"), ("", "unknown")])
def test_location_kinds(loc, kind):
    assert classify_location({"location": loc}, P)[0] == kind


def test_remote_us_but_also_bangalore_is_accepted():
    assert classify_location({"location": "Remote (US) or Bangalore"}, P)[0] == "india"


def test_clean_html_handles_escaped_greenhouse_content():
    assert clean_html("&lt;p&gt;Build &amp;amp; ship&lt;/p&gt;&lt;ul&gt;&lt;li&gt;Python&lt;/li&gt;&lt;/ul&gt;") == "Build & ship\nPython"


# ---- parser ----
def test_parser_accepts_good_jd_and_extracts_skills():
    out = parse(AI_JD + "\nNice to have\nKubernetes and MLOps experience.\n5+ years of experience in ML.")
    assert out["eligible"] and out["years_required"] == 5
    assert {"python", "rag", "langgraph"} <= set(out["must_haves"])
    assert "kubernetes" in out["nice_to_have"]


def test_parser_rejects_non_ai_jd():
    out = parse("We need someone to manage invoices and payroll. " * 15)
    assert not out["eligible"] and "AI keyword" in out["reason"]


def test_parser_rejects_experience_gap_and_flags_stretch():
    assert not parse(AI_JD + " 10+ years of experience required.")["eligible"]
    assert "stretch" in " ".join(parse(AI_JD + " 6 years of experience.")["flags"])


def test_parser_visa_policy_for_abroad():
    nl = {"location": "Amsterdam, Netherlands"}
    assert not parse(AI_JD + " We are unable to sponsor visas.", **nl)["eligible"]
    ok = parse(AI_JD + " Visa sponsorship and relocation support provided.", **nl)
    assert ok["eligible"] and ok["visa"] == "yes"
    unclear = parse(AI_JD, **nl)
    assert unclear["eligible"] and "visa sponsorship unclear" in unclear["flags"][0]


def test_parser_truncated_description_is_not_rejected_on_keywords():
    out = parse("Short snippet about a data role.", description_truncated=True)
    assert out["eligible"] and out["needs_full_jd"]


# ---- search + orchestrator end to end with a fake network ----
def fake_fetch(url, params=None):
    if "greenhouse" in url:
        jobs = [
            {"title": "Senior Generative AI Engineer", "absolute_url": "https://gh.example/1", "company_name": "Acme",
             "location": {"name": "Bangalore"}, "content": "&lt;p&gt;" + AI_JD + "&lt;/p&gt;"},
            {"title": "Office Manager", "absolute_url": "https://gh.example/2", "location": {"name": "Bangalore"}, "content": ""},
            {"title": "LLM Engineer", "absolute_url": "https://gh.example/3", "company_name": "Acme",
             "location": {"name": "Austin, TX"}, "content": AI_JD},
            {"title": "RAG Engineer", "absolute_url": "https://gh.example/4?utm=x", "company_name": "Acme",
             "location": {"name": "Remote - India"}, "content": "payroll and invoices " * 40},
        ]
        return {"jobs": jobs}
    if "lever" in url:
        raise OSError("404")
    if "remotive" in url:
        return {"jobs": [{"title": "AI Agent Engineer", "url": "https://gh.example/1/", "company_name": "Dup",
                          "candidate_required_location": "Worldwide", "description": AI_JD}]}
    raise AssertionError(url)


def test_end_to_end_discovery_parks_jobs_at_parsed():
    profile = {**P, "sources": ["greenhouse", "lever", "remotive", "adzuna"],
               "boards": {"greenhouse": ["acme"], "lever": ["x"], "remotive": {"queries": ["ai"]}}}
    conn = db.connect(":memory:")
    agents = build_agents(profile, fetch=fake_fetch, env={})
    orch = Orchestrator(conn, agents, profile, "s", stop_after=Status.PARSED)
    orch.run_discovery()
    assert [j["title"] for j in db.jobs_with_status(conn, Status.PARSED)] == ["Senior Generative AI Engineer"]
    filtered = {j["title"]: db.get_parsed(conn, j["id"]) for j in db.jobs_with_status(conn, Status.FILTERED)}
    assert set(filtered) == {"LLM Engineer", "RAG Engineer"}
    assert agents['job_search'].impl.stats["not_target_title"] == 1 and agents['job_search'].impl.stats["duplicate"] == 1
    assert any("adzuna skipped" in e for e in agents['job_search'].impl.errors)
    # second run adds nothing: dedupe
    assert orch.run_discovery() == []


def test_stop_after_does_not_change_default_pipeline():
    assert Orchestrator(db.connect(":memory:"), None, P, "s").stop_after is None


def test_remote_restricted_to_other_regions_is_rejected_but_india_friendly_is_kept():
    cfg = load_profile()
    for loc, kind in (("Remote - Canada", "rejected"), ("Remote, EMEA", "rejected"), ("Remote - India", "remote"),
                      ("Remote (APAC)", "remote"), ("Remote", "remote"), ("Remote - Austin; Remote - Dallas", "rejected"),
                      ("Remote - The Netherlands", "rejected"), ("Remote - Bangalore", "remote")):
        assert classify_location({"location": loc}, cfg)[0] == kind, loc
