"""The daily job list: every scored job at or above the threshold that has not been sent yet, best match first.

Each entry has the match %, why it matched, the apply link, and the tailored resume attached.
"""
import re
import shutil
from pathlib import Path

from . import db
from .statuses import Status


def _slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", text or "").strip("_")[:40] or "job"


def pending(conn) -> list[dict]:
    rows = []
    for job in db.jobs_with_status(conn, Status.SCORED):
        score = db.get_score(conn, job["id"])
        if score:
            rows.append({"job": job, "score": score, "parsed": db.get_parsed(conn, job["id"]) or {},
                         "resume": db.get_resume(conn, job["id"]) or {}})
    return sorted(rows, key=lambda r: r["score"]["total"], reverse=True)


def build_digest(rows: list[dict], out_dir="data/out/digest") -> tuple[str, str, list[str]]:
    """Returns (subject, body, attachment paths). Attachments are copied to unique names so they do not collide."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    lines, attachments = [f"JobAgent: {len(rows)} job{'s' if len(rows) != 1 else ''} matched for you today", ""], []
    for i, r in enumerate(rows, 1):
        j, sc = r["job"], r["score"]
        lines += [f"{i}. {sc['total']:.0f}%  {j['title']} @ {j['company']}",
                  f"   {j.get('location') or 'location n/a'}  |  source: {j.get('source')}",
                  f"   Apply: {j['url']}"]
        lines += [f"   - {reason}" for reason in sc.get("reasons", [])[:2]]
        for flag in r["parsed"].get("flags") or []:
            lines.append(f"   ! check: {flag}")
        pdf = r["resume"].get("pdf_path")
        if pdf and Path(pdf).exists():
            name = f"{i:02d}_{_slug(j['company'])}_{_slug(j['title'])}_resume.pdf"
            shutil.copy(pdf, out / name)
            attachments.append(str(out / name))
            lines.append(f"   Resume: {name} (attached)")
        lines.append("")
    if not rows:
        lines.append("No new matches today.")
    return f"[JobAgent] {len(rows)} new job match{'es' if len(rows) != 1 else ''}", "\n".join(lines), attachments


def send_digest(conn, mailbox, to: str | None, out_dir="data/out/digest", send_empty=False) -> str:
    """Emails the list (or, with no mailbox, writes it to out_dir/digest.txt), then marks those jobs LISTED."""
    rows = pending(conn)
    if not rows and not send_empty:
        return "no new matches, nothing sent"
    subject, body, attachments = build_digest(rows, out_dir)
    if mailbox is not None and to:
        mailbox.send(to, subject, body, attachments)
        where = f"emailed to {to}"
    else:
        path = Path(out_dir) / "digest.txt"
        path.write_text(subject + "\n\n" + body, encoding="utf-8")
        where = f"Gmail not configured: written to {path}"
    for r in rows:
        db.set_status(conn, r["job"]["id"], Status.LISTED, "sent in daily list")
    return f"{subject} ({where})"
