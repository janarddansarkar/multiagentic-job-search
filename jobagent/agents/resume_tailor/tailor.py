"""Resume Tailor logic (the ADK agent in agent.py runs the LLM step). The LLM may only rewrite marked
blocks, and every line must cite fact-bank ids.

Guards: unknown or missing fact ids are rejected (claim_check), numbers must appear in the cited facts,
and the master text outside the blocks is never touched. One retry with feedback, then offending lines
are dropped and the master's own lines are kept for any block left empty.
"""
import json
import re
from pathlib import Path

from ...config import resume_base_for
from ...factbank import claim_check
from ...resume_build import CompileError, compile_latex, pdf_pages, resume_diff
from .latex import apply_blocks, parse_blocks

SYSTEM = """You tailor a resume for one job. Rules:
- Use ONLY the facts provided. Every line you write must cite the ids of the facts it comes from.
- Do not add tools, employers, titles, numbers or outcomes that are not in the cited facts.
- Follow each fact's `notes` exactly (attribution rules).
- Put the facts most relevant to the job first. Mirror the job's wording only where a fact supports it.
- Respect each block's kind (bullets or paragraph) and max items. Plain text only, no LaTeX.
Answer with one entry per block id: {"blocks": [{"id": "<block id>", "items": [{"text": "...", "fact_ids": ["..."]}]}]}"""

_NUM = re.compile(r"\d[\d,.]*%?")


def unsupported_numbers(claim: dict, bank: dict) -> list[str]:
    cited = " ".join(bank[i]["text"] for i in claim.get("fact_ids", []) if i in bank)
    return [n for n in _NUM.findall(claim.get("text", "")) if n.rstrip(".,") not in cited]


class ResumeTailor:
    def __init__(self, profile: dict, fact_bank: dict, resume_dir="resume", out_dir="data/out",
                 compile_fn=compile_latex, max_attempts: int = 2):
        self.profile, self.bank = profile, fact_bank
        self.resume_dir, self.out_dir = Path(resume_dir), Path(out_dir)
        self.compile, self.max_attempts = compile_fn, max_attempts

    def load(self, job: dict):
        """Returns (base, master_path, master_text, blocks)."""
        base = resume_base_for(self.profile, job["family"])
        master_path = self.resume_dir / ("resume_1page.tex" if base == "one_page" else "resume_2page.tex")
        if not master_path.exists():
            raise FileNotFoundError(f"missing master resume: {master_path}")
        master = master_path.read_text(encoding="utf-8")
        blocks = parse_blocks(master)
        if not blocks:
            raise ValueError(f"{master_path.name} has no %%TAILOR blocks, nothing to tailor")
        return base, master_path, master, blocks

    def build_prompt(self, job, parsed, blocks, feedback) -> str:
        facts = [{k: v for k, v in f.items() if k in ("id", "source", "text", "skills", "notes")} for f in self.bank.values()]
        job_info = {"title": job["title"], "company": job["company"], "family": job["family"],
                    "must_haves": parsed.get("must_haves"), "nice_to_have": parsed.get("nice_to_have"),
                    "summary": parsed.get("summary")}
        blk = [{"id": b.id, "kind": b.kind, "max_items": b.max_items, "current": b.content} for b in blocks]
        text = f"JOB:\n{json.dumps(job_info)}\n\nFACTS:\n{json.dumps(facts)}\n\nBLOCKS:\n{json.dumps(blk)}"
        return text + (f"\n\nFIX THESE PROBLEMS FROM YOUR LAST ANSWER:\n{feedback}" if feedback else "")

    def validate(self, answer: dict | None, blocks) -> tuple[dict[str, list[dict]], list[str]]:
        by_id = {b["id"]: b.get("items") or [] for b in (answer or {}).get("blocks", [])}
        good: dict[str, list[dict]] = {}
        problems: list[str] = []
        for b in blocks:
            items = by_id.get(b.id, [])
            kept = []
            for claim in items[: b.max_items]:
                if claim_check([claim], self.bank):
                    problems.append(f"[{b.id}] '{claim.get('text', '')[:60]}' cites missing or unknown fact ids")
                elif nums := unsupported_numbers(claim, self.bank):
                    problems.append(f"[{b.id}] '{claim['text'][:60]}' uses numbers not in the cited facts: {nums}")
                else:
                    kept.append(claim)
            if len(items) > b.max_items:
                problems.append(f"[{b.id}] has {len(items)} items, max is {b.max_items}")
            good[b.id] = kept
        return good, problems

    def render(self, job, base, master_path, master, good, notes, last: bool) -> tuple[dict | None, str | None]:
        """Writes tex, compiles, checks pages. Returns (result, None) or (None, feedback) to retry."""
        job_dir = self.out_dir / job["id"]
        job_dir.mkdir(parents=True, exist_ok=True)
        tex = apply_blocks(master, {k: [c["text"] for c in v] for k, v in good.items()})
        tex_path = job_dir / "resume.tex"
        tex_path.write_text(tex, encoding="utf-8")
        pdf = self.compile(tex_path, job_dir)
        pages = pdf_pages(pdf)
        if base == "one_page" and pages and pages > 1:
            if not last:
                return None, f"The resume is {pages} pages; it must fit on one. Use fewer or shorter lines."
            raise CompileError(f"tailored one-page resume is {pages} pages")
        diff_path = job_dir / "resume.diff"
        diff_path.write_text(resume_diff(master, tex, master_path.name, "resume.tex"), encoding="utf-8")
        claims = [c for v in good.values() for c in v]
        (job_dir / "claims.json").write_text(json.dumps({"claims": claims, "dropped": notes}, indent=2))
        return {"base": base, "pdf_path": str(pdf), "diff_path": str(diff_path), "pages": pages,
                "claims": claims, "dropped": notes}, None
