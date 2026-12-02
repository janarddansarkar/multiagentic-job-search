"""Run the four fixture jobs through the orchestrator with stub agents.

    python -m jobagent.demo
"""
import logging
import os

from . import db
from .agents.stubs import StubAgents
from .config import load_profile
from .orchestrator import Orchestrator
from .statuses import Status
from .tokens import make_token


def main():
    logging.basicConfig(level=logging.WARNING)
    conn = db.connect(":memory:")
    agents, secret = StubAgents(), os.environ.get("APPROVAL_SECRET", "demo-secret")
    orch = Orchestrator(conn, agents, load_profile(), secret, dry_run=False)

    print("== Daily discovery run ==")
    orch.run_discovery()
    show(conn)

    print("\n== You reply APPLY to the two approval emails ==")
    for mail in agents.sent_emails:
        job_id = mail["job_id"]
        agents.pending_replies.append({"job_id": job_id, "token": make_token(job_id, secret), "decision": "APPLY"})
    orch.process_replies()
    show(conn)

    print("\n== Hourly inbox monitor ==")
    for alert in orch.run_inbox_monitor():
        print("ALERT:", alert["summary"])
    show(conn)


def show(conn):
    for status in Status:
        for job in db.jobs_with_status(conn, status):
            print(f"  {job['id']}  {status.value:<18} {job['title']} @ {job['company']}")


if __name__ == "__main__":
    main()
