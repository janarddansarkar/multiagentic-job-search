"""Cheap, deterministic filters driven by config/search_profile.yaml: title family, exclusions, location."""
import re

from ...text import kw_pattern

TITLE_ALIASES = {"ml engineer": "machine learning engineer", "ml scientist": "ml scientist"}

COUNTRY_TOKENS = {
    "US": [r"united states", r"\busa\b", r"\bu\.s\.a?\b", r"\bus\b"],
    "IN": [r"\bindia\b"],
    "DE": [r"germany", r"deutschland", r"berlin", r"munich", r"münchen", r"hamburg", r"frankfurt"],
    "NL": [r"netherlands", r"amsterdam", r"rotterdam", r"utrecht", r"eindhoven", r"the hague"],
    "CA": [r"canada", r"toronto", r"vancouver", r"montreal", r"montréal", r"ottawa", r"calgary"],
    "SG": [r"singapore"],
    "AU": [r"australia", r"sydney", r"melbourne", r"brisbane", r"perth", r"canberra"],
}
OPEN_REMOTE = re.compile(r"worldwide|anywhere|global|apac|asia|\bindia\b", re.IGNORECASE)
REMOTE = re.compile(r"remote|work from home|anywhere|worldwide", re.IGNORECASE)


def _mentions(text: str, code: str) -> bool:
    patterns = COUNTRY_TOKENS.get(code) or [r"\b" + re.escape(code) + r"\b"]  # unknown names match as plain words
    return any(re.search(p, text, re.IGNORECASE) for p in patterns)


def classify_family(title: str, profile: dict) -> str | None:
    """Family whose configured title is the longest match inside the job title."""
    norm = title.lower()
    for alias, canon in TITLE_ALIASES.items():
        norm = norm.replace(alias, canon)
    best, best_len = None, 0
    for family, titles in profile["titles"].items():
        for t in titles:
            if len(t) > best_len and re.search(r"(?<![a-z])" + re.escape(t.lower()) + r"(?![a-z])", norm):
                best, best_len = family, len(t)
    return best


def excluded_title_word(title: str, profile: dict) -> str | None:
    for word in profile.get("exclude_title_words", []):
        if re.search(r"\b" + re.escape(word) + r"\b", title, re.IGNORECASE):
            return word
    return None


def classify_location(job: dict, profile: dict) -> tuple[str, str | None, str | None]:
    """Returns (kind, country, reject_reason). kind: remote | india | abroad | unknown | rejected."""
    cfg = profile["locations"]
    text = " ".join(str(x) for x in (job.get("location"), job.get("candidate_required_location")) if x)
    hint = (job.get("country") or "").upper()
    if not text.strip() and not hint and not job.get("remote"):
        return "unknown", None, None

    remote_reason = None
    if job.get("remote") or REMOTE.search(text):
        restricted = [c for c in cfg["remote"]["reject_if_restricted_to"] if _mentions(text, c)]
        named = re.sub(r"remote|hybrid|work from home|\bwfh\b|[^\w]+", " ", text, flags=re.IGNORECASE).strip()
        india_city = any(c.lower() in text.lower() for c in cfg["india_onsite_or_hybrid"])
        if restricted and not OPEN_REMOTE.search(text):
            remote_reason = f"remote restricted to {'/'.join(restricted)} residents"
        elif named and not OPEN_REMOTE.search(text) and not india_city:
            remote_reason = f"remote tied to a place outside India: {text.strip()}"  # e.g. "Remote - Austin"
        elif cfg["remote"]["allowed"]:
            return "remote", None, None
        else:
            remote_reason = "remote roles not allowed"

    low = text.lower()
    if any(city.lower() in low for city in cfg["india_onsite_or_hybrid"]):
        return "india", "IN", None
    for code in cfg["abroad"]["countries"]:
        if _mentions(text, code) or hint == code:
            return "abroad", code, None
    return "rejected", None, remote_reason or f"location not in target list: {text.strip() or hint}"


def prefilter(job: dict, profile: dict) -> tuple[str | None, str | None]:
    """Returns (family, reject_reason). family None means the title is not a target role: drop silently."""
    family = classify_family(job.get("title", ""), profile)
    if family is None:
        return None, None
    word = excluded_title_word(job["title"], profile)
    if word:
        return family, f"title contains '{word}'"
    _, _, reason = classify_location(job, profile)
    return family, reason
