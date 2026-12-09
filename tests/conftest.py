import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# The user's live config turns auto-apply on. Tests assume the ask-first flow unless they opt in explicitly,
# so wrap load_profile before any test module imports it.
from jobagent import config  # noqa: E402

_original = config.load_profile


def _load_profile(*a, **kw):
    p = _original(*a, **kw)
    p["approval"] = {**p["approval"], "auto_apply_threshold": 0}
    return p


config.load_profile = _load_profile
