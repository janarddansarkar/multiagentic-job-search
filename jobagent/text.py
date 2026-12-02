"""Small text helpers shared by sources and the JD parser."""
import html
import re

_BLOCK = re.compile(r"(?i)</(p|div|li|h[1-6]|tr)>|<br\s*/?>|<li[^>]*>")
_TAG = re.compile(r"<[^>]+>")


def clean_html(raw: str | None) -> str:
    """HTML (possibly entity-escaped, as Greenhouse sends it) to plain text with line breaks kept."""
    if not raw:
        return ""
    text = html.unescape(raw) if "&lt;" in raw else raw
    text = _BLOCK.sub("\n", text)
    text = html.unescape(_TAG.sub(" ", text))
    text = re.sub(r"[ \t ]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n", text)
    return "\n".join(line.strip() for line in text.splitlines()).strip()


def kw_pattern(keyword: str) -> re.Pattern:
    """Case-insensitive whole-word match that also accepts a plural 's' (agent -> agents)."""
    return re.compile(r"(?<![\w])" + re.escape(keyword) + r"s?(?![\w])", re.IGNORECASE)
