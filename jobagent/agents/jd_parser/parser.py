"""JD Parser agent: rule-based (no LLM). Turns a job posting into structured facts and an eligibility call.

Output keys: eligible, reason, summary, must_haves, nice_to_have, years_required, work_mode,
location_kind, visa, flags, ai_keyword_hits, jd_chars, needs_full_jd.
"""
import json
import re

from ..job_search.filters import classify_location
from ...text import kw_pattern

MIN_FULL_JD_CHARS = 400   # shorter text (e.g. Adzuna snippets) is not judged on keywords
MIN_AI_HITS = 2
MAX_YEARS_GAP = 2         # reject when the JD asks for more than candidate years + this

SKILLS = [
    "python", "pytorch", "tensorflow", "scikit-learn", "sql", "spark", "airflow", "fastapi", "docker",
    "kubernetes", "aws", "gcp", "azure", "langchain", "langgraph", "llamaindex", "openai", "gemini",
    "rag", "llm", "agents", "embeddings", "vector database", "pinecone", "weaviate", "faiss", "pgvector",
    "elasticsearch", "fine-tuning", "lora", "prompt engineering", "evaluation", "mlops", "huggingface",
    "transformers", "nlp", "mcp", "typescript", "java", "go",
]
NICE_SPLIT = re.compile(r"(?im)^.{0,40}(nice to have|good to have|preferred|bonus|a plus|pluses).{0,40}$")
YEARS = re.compile(r"(\d{1,2})\s*\+?\s*(?:(?:-|–|to)\s*\d{1,2}\s*\+?\s*)?years?", re.IGNORECASE)
VISA_NO = re.compile(
    r"(?:no|not|unable to|cannot|can't|won't|will not|do not|don't|does not)\s+(?:\w+\s+){0,3}(?:sponsor|visa)"
    r"|without\s+(?:the need for\s+)?(?:visa\s+)?sponsorship|sponsorship\s+(?:is\s+)?not\s+(?:available|offered|provided)",
    re.IGNORECASE)
VISA_YES = re.compile(
    r"visa\s+sponsorship|sponsor(?:ship)?\s+(?:is\s+)?(?:available|provided|offered)|we\s+(?:will\s+)?sponsor"
    r"|relocation\s+(?:assistance|support|package|bonus)|sponsor\s+(?:your\s+)?visa", re.IGNORECASE)
WORK_AUTH = re.compile(r"(?:must|need to|required to)\s+(?:\w+\s+){0,4}(?:authori[sz]ed|eligible|right)\s+to\s+work", re.IGNORECASE)


def _skills_in(text: str) -> list[str]:
    hits = [(m.start(), s) for s in SKILLS if (m := kw_pattern(s).search(text))]
    return [s for _, s in sorted(hits)]


def _years_required(text: str) -> int | None:
    found = []
    for m in YEARS.finditer(text):
        window = text[max(0, m.start() - 80): m.end() + 80].lower()
        if "experience" in window or "exp." in window:
            found.append(int(m.group(1)))
    return max(found) if found else None


def _visa(text: str) -> str:
    if VISA_NO.search(text):
        return "no"
    if VISA_YES.search(text):
        return "yes"
    return "unclear"


class JDParser:
    def __init__(self, profile: dict):
        self.profile = profile

    def parse(self, job: dict) -> dict:
        raw = json.loads(job["raw_json"]) if job.get("raw_json") else {}
        posting = {**raw, **{k: v for k, v in job.items() if k != "raw_json" and v is not None}}
        desc = raw.get("description", "")
        title = posting.get("title", "")
        flags: list[str] = []

        kind, country, _ = classify_location(posting, self.profile)
        needs_full = len(desc) < MIN_FULL_JD_CHARS or bool(raw.get("description_truncated"))
        if needs_full:
            flags.append("short or truncated description: open the posting to read the full JD")

        # AI relevance
        kws = [k for k in self.profile.get("ai_keywords", []) if kw_pattern(k).search(desc + " " + title)]
        result = {
            "eligible": True, "reason": "", "location_kind": kind, "ai_keyword_hits": kws,
            "jd_chars": len(desc), "needs_full_jd": needs_full, "flags": flags,
        }
        if not needs_full and len(kws) < self.profile.get("ai_keywords_min", MIN_AI_HITS):
            return self._reject(result, f"JD mentions only {len(kws)} AI keyword(s): {', '.join(kws) or 'none'}")

        # experience gap
        years = _years_required(desc)
        cand = self.profile.get("candidate", {}).get("min_years_experience")
        result["years_required"] = years
        if years and cand and years > cand + MAX_YEARS_GAP:
            return self._reject(result, f"asks for {years}+ years, candidate has {cand}")
        if years and cand and years > cand:
            flags.append(f"asks for {years}+ years (stretch)")

        # visa for onsite abroad roles
        visa = "n/a"
        if kind == "abroad":
            visa = _visa(desc)
            cfg = self.profile["locations"]["abroad"]
            if cfg.get("require_visa_sponsorship"):
                if visa == "no":
                    return self._reject({**result, "visa": visa}, f"no visa sponsorship for {country} role")
                if visa == "unclear":
                    if cfg.get("visa_unclear_policy", "flag") == "drop":
                        return self._reject({**result, "visa": visa}, "visa sponsorship unclear")
                    flags.append("visa sponsorship unclear" + (": work authorization required" if WORK_AUTH.search(desc) else ""))
        elif kind == "unknown":
            flags.append("location missing in listing")
        result["visa"] = visa

        # skills and work mode
        split = NICE_SPLIT.search(desc)
        required_part, nice_part = (desc[:split.start()], desc[split.start():]) if split else (desc, "")
        must = _skills_in(required_part) or _skills_in(desc)
        result["must_haves"] = must
        result["nice_to_have"] = [s for s in _skills_in(nice_part) if s not in must]
        low = (desc + " " + posting.get("location", "")).lower()
        result["work_mode"] = ("remote" if kind == "remote" else "hybrid" if "hybrid" in low
                               else "onsite" if re.search(r"on-?site|in[- ]office", low) else "unspecified")
        result["summary"] = (f"{title} @ {posting.get('company', '')} | {kind}/{result['work_mode']} | "
                             f"{len(kws)} AI keywords | years: {years or 'n/a'} | visa: {visa}")
        return result

    @staticmethod
    def _reject(result: dict, reason: str) -> dict:
        result.update(eligible=False, reason=reason, summary=f"rejected: {reason}",
                      must_haves=[], nice_to_have=[], work_mode="unspecified")
        result.setdefault("visa", "n/a")
        return result
