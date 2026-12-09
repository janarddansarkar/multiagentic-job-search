from jobagent import db
from jobagent.digest import pending, send_digest
from jobagent.statuses import Status


class Box:
    def __init__(self):
        self.sent = []

    def send(self, to, subject, body, attachments):
        self.sent.append((to, subject, body, list(attachments)))


def _scored_job(conn, tmp_path, n, total, flags=()):
    jid, _ = db.upsert_new_job(conn, {"url": f"https://x/{n}", "title": f"AI Engineer {n}", "company": f"Co{n}",
                                      "location": "Bangalore", "source": "t"})
    pdf = tmp_path / f"r{n}.pdf"
    pdf.write_bytes(b"%PDF")
    db.save_parsed(conn, jid, {"flags": list(flags)})
    db.save_resume_version(conn, jid, {"base": "one_page", "pdf_path": str(pdf)})
    db.save_score(conn, jid, {"total": total, "breakdown": {}, "reasons": [f"reason {n}"]})
    for s in (Status.PARSED, Status.TAILORED, Status.SCORED):
        db.set_status(conn, jid, s)
    return jid


def test_digest_emails_best_first_with_unique_attachments_and_marks_listed(tmp_path):
    conn, box = db.connect(":memory:"), Box()
    a, b = _scored_job(conn, tmp_path, 1, 70), _scored_job(conn, tmp_path, 2, 91, flags=["visa unclear"])
    msg = send_digest(conn, box, "me@example.com", out_dir=tmp_path / "d")
    (to, subject, body, atts), = box.sent
    assert to == "me@example.com" and "2 new job matches" in subject
    assert body.index("91%") < body.index("70%") and "https://x/2" in body and "visa unclear" in body
    assert len(atts) == 2 and len(set(atts)) == 2
    assert db.get_status(conn, a) == Status.LISTED and db.get_status(conn, b) == Status.LISTED
    assert pending(conn) == [] and send_digest(conn, box, "me@example.com", out_dir=tmp_path / "d").startswith("no new")
    assert len(box.sent) == 1  # nothing new, nothing sent


def test_digest_without_gmail_writes_a_file(tmp_path):
    conn = db.connect(":memory:")
    _scored_job(conn, tmp_path, 1, 75)
    out = send_digest(conn, None, None, out_dir=tmp_path / "d")
    assert "Gmail not configured" in out and "75%" in (tmp_path / "d" / "digest.txt").read_text()
