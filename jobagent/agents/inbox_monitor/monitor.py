"""Inbox Monitor agent: watches your inbox for replies to jobs you applied to.

Matching is by company name in the sender or subject only (not the body), to avoid false matches.
Auto-acknowledgements are ignored on purpose: the orchestrator marks a job RESPONDED on the first event, and an
"application received" mail must not hide a later interview invite. One event per job per run, most important first.
"""
import datetime as dt
import re

QUERY = 'newer_than:14d -from:{me} -subject:"[JobAgent]"'
LABELS = [  # checked in this order: a rejection that mentions "interview" is still a rejection
    ("rejection", r"unfortunately|not (be )?moving forward|regret to inform|decided to (pursue|move forward with) other"
                  r"|will not be (proceeding|moving)|no longer (being )?considered|position has been filled"),
    ("assessment", r"assessment|coding (challenge|test)|take[- ]home|hackerrank|codility|codesignal|technical test"),
    ("interview", r"interview|schedule a (call|chat|time)|availability|speak with you|chat with (you|our)|next steps? call"),
]
PRIORITY = {"interview": 0, "assessment": 1, "rejection": 2}
SUFFIX = re.compile(r"\b(inc|llc|ltd|limited|gmbh|corp|corporation|co|pte|pty|ag|bv|plc)\b\.?", re.I)


def classify(subject: str, body: str) -> str | None:
    text = f"{subject}\n{(body or '')[:1500]}"
    return next((label for label, pat in LABELS if re.search(pat, text, re.I)), None)


def _company_pattern(company: str) -> re.Pattern | None:
    name = re.sub(r"\s+", " ", SUFFIX.sub("", company or "")).strip(" ,.")
    return re.compile(r"(?<!\w)" + re.escape(name) + r"(?!\w)", re.I) if len(name) >= 3 else None


class InboxMonitor:
    def __init__(self, mailbox, my_address: str, max_results: int = 50):
        self.mailbox, self.me, self.max_results = mailbox, my_address, max_results

    def monitor(self, applied_jobs: list[dict]) -> list[dict]:
        messages = self.mailbox.fetch(QUERY.format(me=self.me), max_results=self.max_results)
        best: dict[str, tuple[int, dict]] = {}
        for job in applied_jobs:
            pat = _company_pattern(job["company"])
            since = dt.datetime.fromisoformat(job["updated_at"]).timestamp() * 1000  # when it became APPLIED
            for msg in messages:
                if not pat or msg.get("ts", 0) < since or not pat.search(f"{msg['from']} {msg['subject']}"):
                    continue
                label = classify(msg["subject"], msg["body"])
                if not label:
                    continue
                rank = PRIORITY[label]
                if job["id"] not in best or rank < best[job["id"]][0]:
                    best[job["id"]] = (rank, {"job_id": job["id"], "gmail_id": msg["id"], "label": label,
                                              "summary": f"{label}: {msg['subject'][:90]}"})
        return [ev for _, ev in best.values()]
