"""Mailbox interface the Notifier talks to. Gmail in production, a fake in tests."""
from typing import Protocol

from .gmail_client import fetch_messages, get_service, send_email


class Mailbox(Protocol):
    def send(self, to: str, subject: str, body: str, attachments: list[str]) -> None: ...
    def fetch(self, query: str, max_results: int = 20) -> list[dict]: ...   # [{id, subject, from, body, ts}] oldest first


class GmailMailbox:
    def __init__(self, service=None):
        self.service = service or get_service()

    def send(self, to, subject, body, attachments=()):
        send_email(self.service, to, subject, body, list(attachments))

    def fetch(self, query, max_results=20):
        return fetch_messages(self.service, query, max_results)
