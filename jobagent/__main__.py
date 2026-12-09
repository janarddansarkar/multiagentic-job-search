"""    python -m jobagent setup       # open the setup page: details, resume upload, keyword check, launch
    python -m jobagent discovery   # search, parse, tailor, score, send approval emails (daily)
    python -m jobagent replies     # read APPLY/SKIP replies, apply to approved jobs, close stale approvals (every 15 min)
    python -m jobagent digest      # (digest mode) email the list of matched jobs now; `discovery` does this too
    python -m jobagent report      # email the daily summary: jobs applied today with match % (evening)
    python -m jobagent inbox       # check replies from companies you applied to; emails you on interview/assessment (hourly)
"""
import sys
from collections import Counter

from . import db
from .runtime import build
from .statuses import Status


def _summary(events):
    print("moves:", dict(Counter(e["status"] for e in events if e["status"] and e["agent"] != "Job Search")))
    for e in events:
        if e["agent"] in ("Notifier", "Applier"):
            print(f"  {e['job_id']} {e['agent']}: {e['note']}")


def _digest_main(orch, cmd):
    import os
    from pathlib import Path

    from .digest import send_digest

    if cmd not in ("discovery", "digest"):
        print(f"`{cmd}` is not used in digest mode (no approvals or applying). Use discovery or digest.")
        return 1
    if cmd == "discovery":
        events = orch.run_discovery() + orch.resume_pending()
        searcher = orch.agents["job_search"].impl
        print("search stats:", searcher.stats)
        for err in searcher.errors:
            print("source problem:", err)
        _summary(events)
    mailbox = None
    if os.environ.get("GMAIL_ADDRESS") and Path("secrets/credentials.json").exists():
        from .agents.notifier.mailbox import GmailMailbox

        mailbox = GmailMailbox()
    print(send_digest(orch.conn, mailbox, os.environ.get("GMAIL_ADDRESS")))
    return 0


def main(argv):
    cmd = argv[1] if len(argv) > 1 else ""
    if cmd == "setup":
        from .setup_app.server import main as setup_main

        return setup_main()
    if cmd not in ("discovery", "replies", "inbox", "report", "digest"):
        print(__doc__)
        return 1
    orch, mode = build()
    if mode == "digest":
        return _digest_main(orch, cmd)
    if cmd == "discovery":
        events = orch.run_discovery() + (orch.resume_pending() if mode != "phase2" else [])
        searcher = orch.agents["job_search"].impl
        print("search stats:", searcher.stats)
        for err in searcher.errors:
            print("source problem:", err)
        _summary(events)
        for job in db.jobs_with_status(orch.conn, orch.stop_after or Status.AWAITING_APPROVAL):
            sc = db.get_score(orch.conn, job["id"])
            print(f"  {job['status']}  {sc['total'] if sc else '-'}  {job['title']} @ {job['company']}")
    else:
        if mode not in ("phase4", "phase5"):
            print(f"{cmd} needs Phase 4 setup (Gmail).")
            return 1
        if cmd == "report":
            import os

            from .report import send_report

            subject = send_report(orch.conn, orch.agents["notifier"].impl.mailbox, os.environ["GMAIL_ADDRESS"], orch.dry_run)
            print("sent:", subject)
            return 0
        if cmd == "inbox":
            if mode != "phase5":
                print("inbox needs Phase 5 setup (data/applicant.yaml).")
                return 1
            for ev in orch.run_inbox_monitor():  # interview/assessment alert emails are sent by the alerter agent
                job = db.get_job(orch.conn, ev["job_id"])
                print(f"ALERT {ev['label']}: {job['title']} @ {job['company']}")
            print("inbox checked")
            return 0
        events = orch.process_replies()
        closed = orch.close_stale()
        _summary(events)
        print("closed stale:", closed or "none")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
