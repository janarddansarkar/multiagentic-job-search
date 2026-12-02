"""Fact bank: the only source the Resume Tailor and Applier may draw claims from.

Each fact has a stable id. Every sentence the tailor writes must cite fact ids,
and claim_check rejects anything that cites an unknown fact or none at all.
"""
from pathlib import Path

import yaml

REQUIRED = ("id", "source", "text")


class FactBankError(ValueError):
    pass


def load_fact_bank(path: str | Path) -> dict[str, dict]:
    with open(path, encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    facts = data.get("facts", [])
    bank: dict[str, dict] = {}
    for fact in facts:
        missing = [k for k in REQUIRED if not fact.get(k)]
        if missing:
            raise FactBankError(f"fact {fact.get('id', '?')} is missing {missing}")
        if fact["id"] in bank:
            raise FactBankError(f"duplicate fact id: {fact['id']}")
        bank[fact["id"]] = fact
    return bank


def claim_check(claims: list[dict], bank: dict[str, dict]) -> list[dict]:
    """claims: [{'text': str, 'fact_ids': [str]}]. Returns the claims that are NOT supported."""
    bad = []
    for claim in claims:
        ids = claim.get("fact_ids") or []
        if not ids or any(i not in bank for i in ids):
            bad.append(claim)
    return bad
