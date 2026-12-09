"""Daily summary email: what the agent applied to today, with match %, plus what still needs you."""
import datetime as dt

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))


def day_start_utc(now: dt.datetime | None = None, tz: dt.timezone = IST) -> str:
    now = now or dt.datetime.now(tz)
    return now.astimezone(tz).replace(hour=0, minute=0, second=0, microsecond=0).astimezone(dt.timezone.utc).isoformat(timespec="seconds")


def _rows(conn, sql, since):
    return [dict(r) for r in conn.execute(sql, (since,)).fetchall()]


def build_report(conn, since_iso: str, dry_run: bool = False) -> tuple[str, str]:
    base = ("SELECT j.title, j.company, j.location, j.url, j.status, s.total AS score, a.outcome, a.note, a.dry_run "
            "FROM applications a JOIN jobs j ON j.id=a.job_id LEFT JOIN scores s ON s.job_id=j.id "
            "WHERE a.created_at>=? ")
    applied = _rows(conn, base + "AND a.outcome='APPLIED' AND a.dry_run=0 ORDER BY s.total DESC", since_iso)
    dry = _rows(conn, base + "AND a.dry_run=1 ORDER BY s.total DESC", since_iso)
    manual = _rows(conn, base + "AND a.outcome='NEEDS_MANUAL' AND a.dry_run=0 ORDER BY s.total DESC", since_iso)
    waiting = _rows(conn, "SELECT j.title, j.company, j.url, s.total AS score FROM jobs j LEFT JOIN scores s ON s.job_id=j.id "
                          "WHERE j.status='AWAITING_APPROVAL' AND j.updated_at>=? ORDER BY s.total DESC", since_iso)
    found = conn.execute("SELECT COUNT(*) FROM jobs WHERE created_at>=?", (since_iso,)).fetchone()[0]
    low = conn.execute("SELECT COUNT(*) FROM jobs WHERE status='LOW_MATCH' AND updated_at>=?", (since_iso,)).fetchone()[0]

    def line(r):
        return f"  - {r['score'] or 0:.0f}%  {r['title']} @ {r['company']} ({r['location'] or 'n/a'})\n      {r['url']}"

    out = [f"JobAgent daily summary", "",
           f"Applied today: {len(applied)}   |   found: {found}   |   below threshold: {low}   |   waiting for your reply: {len(waiting)}", ""]
    out += ["APPLIED (match %):", *(map(line, applied) or ["  none"]), ""]
    if dry:
        out += ["DRY RUN (form filled, NOT submitted; set DRY_RUN=false to submit):", *map(line, dry), ""]
    if manual:
        out += ["NEEDS YOU (the agent could not finish these, open the link and apply yourself):",
                *[line(r) + f"\n      why: {r['note']}" for r in manual], ""]
    if waiting:
        out += ["WAITING FOR YOUR REPLY (reply APPLY or SKIP to the approval email):", *map(line, waiting), ""]
    return f"[JobAgent] Daily summary: {len(applied)} applied", "\n".join(out)


def send_report(conn, mailbox, to: str, dry_run: bool = False, now: dt.datetime | None = None) -> str:
    subject, body = build_report(conn, day_start_utc(now), dry_run)
    mailbox.send(to, subject, body, [])
    return subject
