"""Notifier agent: sends the approval email, then reads your APPLY / SKIP replies.

The email subject carries a signed tag (APPLY-<job id>-<token>). A reply only counts if it comes from your own
address, keeps the tag, and starts with APPLY or SKIP. The orchestrator then re-checks the token.
"""
from pathlib import Path

from ... import tokens
from .approvals import parse_reply

QUERY = 'subject:"[JobAgent]" from:{me} newer_than:4d'
DIFF_LINES = 30


def compose(job: dict, score: dict, resume: dict, parsed: dict, token: str) -> tuple[str, str]:
    subject = f"[JobAgent] {score['total']:.0f}% {job['title']} @ {job['company']} {tokens.subject_tag(job['id'], token)}"
    b = score.get("breakdown", {})
    lines = [
        "JobAgent approval request", "",
        f"{job['title']} at {job['company']}",
        f"{job.get('location') or 'location n/a'}  |  source: {job.get('source')}  |  family: {job.get('family')}",
        f"Posting: {job['url']}", "",
        f"MATCH {score['total']:.0f}/100  (" + ", ".join(f"{k} {v:.0f}" for k, v in b.items()) + ")",
        *[f"  - {r}" for r in score.get("reasons", [])], "",
    ]
    flags = parsed.get("flags") or []
    if flags:
        lines += ["CHECK BEFORE APPLYING:", *[f"  ! {f}" for f in flags], ""]
    lines.append(f"Resume: {resume.get('base', '').replace('_', ' ')} version attached.")
    diff = _read(resume.get("diff_path"))
    if diff:
        shown = diff.splitlines()[:DIFF_LINES]
        lines += ["Changes from your master resume:", *[f"  {ln}" for ln in shown]]
        if len(diff.splitlines()) > DIFF_LINES:
            lines.append("  ... (full diff in data/out)")
    lines += ["", "Reply to this email with a single word as the first line: APPLY or SKIP.",
              "Keep the subject line unchanged. No reply within the timeout closes the job."]
    return subject, "\n".join(lines)


def _read(path) -> str:
    try:
        return Path(path).read_text(encoding="utf-8") if path else ""
    except OSError:
        return ""


class Notifier:
    def __init__(self, mailbox, my_address: str):
        self.mailbox, self.me = mailbox, my_address

    def notify(self, job, score, resume, parsed, token) -> None:
        subject, body = compose(job, score, resume, parsed, token)
        pdf = resume.get("pdf_path")
        self.mailbox.send(self.me, subject, body, [pdf] if pdf and Path(pdf).exists() else [])

    def poll_replies(self) -> list[dict]:
        """Valid replies, oldest first. If one job has both APPLY and SKIP, only SKIP is kept (the safe side)."""
        found = []
        for msg in self.mailbox.fetch(QUERY.format(me=self.me)):
            reply = parse_reply(msg["subject"], msg["body"], msg["from"], self.me)
            if reply:
                found.append(reply)
        skipped = {r["job_id"] for r in found if r["decision"] == "SKIP"}
        return [r for r in found if r["job_id"] not in skipped or r["decision"] == "SKIP"]

    def alert(self, job: dict, event: dict) -> None:
        """Tell you about an interview or assessment email. No approval tag, so it can never parse as a reply."""
        self.mailbox.send(self.me, f"[JobAgent] ALERT {event['label']}: {job['title']} @ {job['company']}",
                          f"{event['summary']}\n\nPosting: {job['url']}\nOpen your inbox: the company's mail is there.", [])
