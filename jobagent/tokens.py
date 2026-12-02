"""Per-job approval tokens. Only someone who got the email can produce a valid reply."""
import base64
import hmac
import hashlib
import re

TAG_RE = re.compile(r"APPLY-(J-[0-9a-f]{10})-([a-z2-7]{8})")


def make_token(job_id: str, secret: str) -> str:
    digest = hmac.new(secret.encode(), job_id.encode(), hashlib.sha256).digest()
    return base64.b32encode(digest)[:8].decode().lower()


def verify(job_id: str, token: str, secret: str) -> bool:
    return hmac.compare_digest(make_token(job_id, secret), (token or "").lower())


def subject_tag(job_id: str, token: str) -> str:
    return f"APPLY-{job_id}-{token}"
