"""Match Scorer agent. Weights come from config (skills 40, role_fit 25, experience 20, nice_to_have 15).

skills, experience and nice_to_have are computed in code from the parsed JD and the fact bank.
Only role_fit asks the LLM (an ADK LlmAgent in agent.py), and it sees the facts, so it cannot reward
skills you do not have.
"""
import json

from ...text import kw_pattern

SYSTEM = """You judge how well a candidate fits a job's role, level and domain, using ONLY the candidate facts.
Score 0-100 (90+ = close to ideal match, 50 = partial, below 30 = different kind of role).
"""


# JD wording -> other ways the same skill shows up in a resume. Conservative: only true equivalents.
SYNONYMS = {
    "llm": ["generative ai", "genai", "large language model", "gpt", "llms"],
    "agents": ["agentic", "agent"],
    "embeddings": ["embedding", "vector search"],
    "vector database": ["vector db", "vector dbs", "chromadb", "faiss", "pinecone", "weaviate", "pgvector"],
    "evaluation": ["evals", "eval", "evaluated"],
    "fine-tuning": ["fine tuning", "finetuning", "llm fine-tuning"],
    "prompt engineering": ["prompt-engineering", "prompting"],
    "nlp": ["natural language", "natural-language"],
    "mlops": ["mlflow", "ml pipelines"],
    "transformers": ["bert", "huggingface", "hugging face"],
    "elasticsearch": ["bm25", "opensearch"],
    "gemini": ["gemini"],
}


def _norm(s: str) -> str:
    return s.lower().replace("-", " ").replace("_", " ").strip()


class MatchScorer:
    def __init__(self, profile: dict, fact_bank: dict):
        self.profile, self.bank = profile, fact_bank
        self.weights = profile["scoring"]["weights"]
        self.candidate_years = profile.get("candidate", {}).get("min_years_experience")
        self.fact_skills = {_norm(s) for f in fact_bank.values() for s in f.get("skills", [])}

    def _has(self, skill: str) -> bool:
        for term in [skill, *SYNONYMS.get(_norm(skill), [])]:
            if _norm(term) in self.fact_skills:
                return True
            pat = kw_pattern(term)
            if any(pat.search(f["text"]) for f in self.bank.values()):
                return True
        return False

    def _coverage(self, wanted: list[str], label: str, reasons: list[str]) -> float:
        if not wanted:
            reasons.append(f"{label}: none listed, neutral 50")
            return 50.0
        have = [s for s in wanted if self._has(s)]
        missing = [s for s in wanted if s not in have]
        reasons.append(f"{label}: {len(have)}/{len(wanted)} covered" + (f", missing {', '.join(missing)}" if missing else ""))
        return 100.0 * len(have) / len(wanted)

    def _experience(self, parsed: dict, reasons: list[str]) -> float:
        req = parsed.get("years_required")
        if not req or not self.candidate_years:
            reasons.append("experience: no requirement stated, 80")
            return 80.0
        gap = max(0, req - self.candidate_years)
        reasons.append(f"experience: asks {req}+, you have {self.candidate_years}")
        return max(0.0, 100.0 - 25.0 * gap)

    def role_prompt(self, job: dict, parsed: dict) -> str:
        facts = [{"id": f["id"], "source": f["source"], "text": f["text"]} for f in self.bank.values()]
        return (f"JOB: {job['title']} at {job['company']} ({job['family']}). {parsed.get('summary', '')}\n"
                f"Must-haves: {parsed.get('must_haves')}\nFACTS:\n{json.dumps(facts)}")

    def score_with(self, job: dict, parsed: dict, resume: dict, role_fit: dict) -> dict:
        """role_fit: the LLM's {"score": 0-100, "reason": str}."""
        reasons: list[str] = []
        rf = max(0.0, min(100.0, float(role_fit["score"])))
        parts = {
            "skills": self._coverage(parsed.get("must_haves", []), "skills", reasons),
            "experience": self._experience(parsed, reasons),
            "role_fit": rf,
            "nice_to_have": self._coverage(parsed.get("nice_to_have", []), "nice to have", reasons),
        }
        reasons.insert(2, f"role fit {rf:.0f}: {role_fit.get('reason', '')}")
        total = round(sum(parts[k] * self.weights[k] for k in self.weights), 1)
        return {"total": total, "breakdown": {k: round(v, 1) for k, v in parts.items()}, "reasons": reasons}
