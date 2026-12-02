"""Gmail helper: OAuth, send, and read. NOT exercised by unit tests (needs your credentials).

Usage after setup (see README):
    python -m jobagent.agents.notifier.gmail_client send-test      # emails you a test message
    python -m jobagent.agents.notifier.gmail_client read-replies   # prints recent [JobAgent] replies, parsed
"""
import base64
import os
import sys
from email.message import EmailMessage
from pathlib import Path

SCOPES = [
    "https://www.googleapis.com/auth/gmail.send",
    "https://www.googleapis.com/auth/gmail.readonly",
]


def get_service(credentials_path="secrets/credentials.json", token_path="secrets/token.json"):
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow
    from googleapiclient.discovery import build

    creds = None
    if os.path.exists(token_path):
        creds = Credentials.from_authorized_user_file(token_path, SCOPES)
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            flow = InstalledAppFlow.from_client_secrets_file(credentials_path, SCOPES)
            creds = flow.run_local_server(port=0)
        Path(token_path).parent.mkdir(parents=True, exist_ok=True)
        Path(token_path).write_text(creds.to_json())
        os.chmod(token_path, 0o600)
    return build("gmail", "v1", credentials=creds)


def send_email(service, to: str, subject: str, body: str, attachments: list[str] = ()):
    msg = EmailMessage()
    msg["To"], msg["Subject"] = to, subject
    msg.set_content(body)
    for path in attachments:
        data = Path(path).read_bytes()
        subtype = "pdf" if str(path).endswith(".pdf") else "octet-stream"
        msg.add_attachment(data, maintype="application", subtype=subtype, filename=Path(path).name)
    raw = base64.urlsafe_b64encode(msg.as_bytes()).decode()
    return service.users().messages().send(userId="me", body={"raw": raw}).execute()


def _text_of(payload) -> str:
    if payload.get("mimeType") == "text/plain" and payload.get("body", {}).get("data"):
        return base64.urlsafe_b64decode(payload["body"]["data"]).decode("utf-8", "replace")
    for part in payload.get("parts", []) or []:
        text = _text_of(part)
        if text:
            return text
    return ""


def fetch_messages(service, query: str, max_results: int = 20) -> list[dict]:
    ids = service.users().messages().list(userId="me", q=query, maxResults=max_results).execute()
    out = []
    for m in ids.get("messages", []):
        full = service.users().messages().get(userId="me", id=m["id"], format="full").execute()
        headers = {h["name"].lower(): h["value"] for h in full["payload"]["headers"]}
        out.append({"id": m["id"], "subject": headers.get("subject", ""), "from": headers.get("from", ""),
                    "body": _text_of(full["payload"]), "ts": int(full.get("internalDate", 0))})
    return sorted(out, key=lambda m: m["ts"])  # oldest first


def main(argv):
    from dotenv import load_dotenv
    from .approvals import parse_reply

    load_dotenv()
    me = os.environ["GMAIL_ADDRESS"]
    service = get_service()
    cmd = argv[1] if len(argv) > 1 else ""
    if cmd == "send-test":
        send_email(service, me, "[JobAgent] test APPLY-J-0000000000-aaaaaaaa",
                   "Phase 1 test. Reply to this message with the single word APPLY.")
        print("sent. Reply APPLY to it, then run read-replies.")
    elif cmd == "read-replies":
        for msg in fetch_messages(service, 'subject:"[JobAgent]" newer_than:7d'):
            print(msg["subject"], "->", parse_reply(msg["subject"], msg["body"], msg["from"], me))
    else:
        print(__doc__)


if __name__ == "__main__":
    main(sys.argv)
