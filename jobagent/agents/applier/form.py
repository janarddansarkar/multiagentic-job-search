"""Decides what to put in each form field. Pure functions: no browser, fully testable.

Rules: your own `answers` in applicant.yaml win, then built-in contact fields. A required field nobody
answered is never guessed: the whole application is handed back to you as NEEDS_MANUAL.
"""
import re

CONTACT_RULES = [
    (r"first name|given name", lambda a: a["first_name"]),
    (r"last name|surname|family name", lambda a: a["last_name"]),
    (r"full name|legal name|your name|^name\b", lambda a: f"{a['first_name']} {a['last_name']}"),
    (r"e-?mail", lambda a: a["email"]),
    (r"phone|mobile", lambda a: a["phone"]),
    (r"linkedin", lambda a: a.get("linkedin")),
    (r"github", lambda a: a.get("github")),
    (r"website|portfolio|personal site", lambda a: a.get("website")),
    (r"current (company|employer)|present employer", lambda a: a.get("current_company")),
    (r"\bcity\b|location|where are you (based|located)", lambda a: a["location"]),
]
DEMOGRAPHIC = re.compile(r"gender|race|ethnic|veteran|disabilit|pronoun|sexual orientation", re.I)
DECLINE = re.compile(r"decline|prefer not|do not wish|don't wish|not to (say|answer|disclose)", re.I)
YES = {"yes", "true", "y", "agree", "i agree"}


def _norm(label: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[*:]", " ", label or "")).strip().lower()


def _pick_option(options: list[str], answer: str) -> str | None:
    a = answer.strip().lower()
    for test in (lambda o: o.lower() == a, lambda o: o.lower().startswith(a), lambda o: a in o.lower()):
        for o in options:
            if test(o.strip()):
                return o
    return None


def _answer_for(label: str, applicant: dict) -> str | None:
    for rule in applicant.get("answers", []):
        if re.search(rule["match"], label, re.I):
            return str(rule["answer"])
    for pattern, getter in CONTACT_RULES:
        if re.search(pattern, label):
            value = getter(applicant)
            return str(value) if value else None
    return None


def plan(fields: list[dict], applicant: dict, resume_pdf: str) -> tuple[list[dict], list[str]]:
    """fields: [{sel, label, type, required, options}]. Returns (actions, unanswered required labels)."""
    actions, unanswered, resume_done = [], [], False
    for f in fields:
        label, kind, req = _norm(f["label"]), f["type"], f.get("required", False)
        if kind == "file":
            unlabeled_first = not label and not resume_done  # ATS widgets often hide the resume input's label
            if not resume_done and (re.search(r"resume|\bcv\b", label) or unlabeled_first):
                actions.append({"field": f, "op": "upload", "value": resume_pdf})
                resume_done = True
            elif req:
                unanswered.append(f["label"] or "file upload")
            continue
        if DEMOGRAPHIC.search(label) and kind in ("select", "radio"):
            choice = next((o for o in f.get("options", []) if DECLINE.search(o)), None)
            if choice:
                actions.append({"field": f, "op": "choose", "value": choice})
            elif req:
                unanswered.append(f["label"])
            continue
        answer = _answer_for(label, applicant)
        if answer is None:
            if req:
                unanswered.append(f["label"] or f.get("sel", "?"))
            continue
        if kind in ("select", "radio"):
            option = _pick_option(f.get("options", []), answer)
            if option:
                actions.append({"field": f, "op": "choose", "value": option})
            elif req:
                unanswered.append(f"{f['label']} (no option matches '{answer}')")
        elif kind == "checkbox":
            if answer.strip().lower() in YES:
                actions.append({"field": f, "op": "check", "value": True})
            elif req:
                unanswered.append(f["label"])
        else:
            actions.append({"field": f, "op": "fill", "value": answer})
    return actions, unanswered
