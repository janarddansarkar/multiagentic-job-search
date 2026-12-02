"""Parse approval replies. Strict by design: wrong sender, no tag or no clear decision means ignore."""
import re
from email.utils import parseaddr

from ...tokens import TAG_RE

DECISIONS = {"APPLY", "SKIP"}


def parse_reply(subject: str, body: str, sender: str, my_address: str) -> dict | None:
    if parseaddr(sender)[1].strip().lower() != my_address.strip().lower():
        return None
    m = TAG_RE.search(subject or "")
    if not m:
        return None
    own_lines = [ln for ln in (body or "").splitlines() if not ln.lstrip().startswith(">")]
    words = re.findall(r"[A-Za-z]+", "\n".join(own_lines))
    if not words or words[0].upper() not in DECISIONS:
        return None
    return {"job_id": m.group(1), "token": m.group(2), "decision": words[0].upper()}
