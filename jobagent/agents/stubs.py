"""Stub agents with fixed fixtures. They mirror the four scenarios in the plan's simulation.

Real agents replace these in Phases 2 to 5 with the same method signatures.
"""
from .. import tokens

FIXTURES = {
    "https://boards.example.com/northwind/1042": dict(
        source="greenhouse", title="Senior Generative AI Engineer", company="Northwind AI",
        location="Bangalore · hybrid", family="generative_ai", score=86, apply="APPLIED",
        reply_label="interview"),
    "https://boards.example.com/retailmetrics/2077": dict(
        source="adzuna", title="Data Scientist", company="RetailMetrics",
        location="Bangalore · onsite", family="data_science", score=53),
    "https://boards.example.com/delftdata/3310": dict(
        source="greenhouse", title="RAG Engineer", company="Delft Data Co",
        location="Amsterdam, Netherlands · onsite", family="rag_search", score=84, apply="NEEDS_MANUAL"),
    "https://boards.example.com/brightpath/4120": dict(
        source="remotive", title="Staff AI Engineer", company="Brightpath",
        location="Remote · US only", family="core_ai_ml", prefilter_reject="remote restricted to US residents"),
}


class StubAgents:
    def __init__(self):
        self.sent_emails: list[dict] = []
        self.pending_replies: list[dict] = []
        self.applied_calls: list[str] = []

    def search(self, profile):
        return [dict(url=u, **{k: v for k, v in f.items() if k in
                ("source", "title", "company", "location", "family", "prefilter_reject")})
                for u, f in FIXTURES.items()]

    def parse(self, job):
        return {"eligible": True, "summary": f"parsed {job['title']}", "must_haves": ["python", "llm"]}

    def tailor(self, job, parsed):
        base = "two_page" if job["family"] == "data_science" else "one_page"
        return {"base": base, "pdf_path": f"data/out/{job['id']}.pdf", "diff_path": f"data/out/{job['id']}.diff"}

    def score(self, job, parsed, resume):
        total = FIXTURES[job["url"]]["score"]
        return {"total": total, "breakdown": {"stub": total}, "reasons": ["fixture score"]}

    def notify(self, job, score, resume, parsed, token):
        self.sent_emails.append({"job_id": job["id"], "subject_tag": tokens.subject_tag(job["id"], token),
                                 "score": score["total"]})

    def poll_replies(self):
        replies, self.pending_replies = self.pending_replies, []
        return replies

    def apply(self, job, resume, dry_run):
        self.applied_calls.append(job["id"])
        if dry_run:
            return {"outcome": "DRY_RUN", "ats": "stub", "note": "dry run: form filled, not submitted"}
        outcome = FIXTURES[job["url"]].get("apply", "NEEDS_MANUAL")
        note = "submitted" if outcome == "APPLIED" else "CAPTCHA detected, paused"
        return {"outcome": outcome, "ats": "stub", "note": note}

    def monitor(self, applied_jobs):
        events = []
        for job in applied_jobs:
            label = FIXTURES[job["url"]].get("reply_label")
            if label:
                events.append({"job_id": job["id"], "gmail_id": f"msg-{job['id']}", "label": label,
                               "summary": f"{label} email from {job['company']}"})
        return events
