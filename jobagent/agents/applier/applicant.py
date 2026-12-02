"""Your contact details and standing answers for application forms (data/applicant.yaml)."""
from pathlib import Path

import yaml

REQUIRED = ("first_name", "last_name", "email", "phone", "location")


class ApplicantError(ValueError):
    pass


def load_applicant(path: str | Path = "data/applicant.yaml") -> dict:
    with open(path, encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    missing = [k for k in REQUIRED if not str(data.get(k, "")).strip()]
    if missing:
        raise ApplicantError(f"{path}: missing {missing}")
    for a in data.get("answers", []):
        if not a.get("match") or "answer" not in a:
            raise ApplicantError(f"{path}: each answer needs 'match' and 'answer': {a}")
    return data
