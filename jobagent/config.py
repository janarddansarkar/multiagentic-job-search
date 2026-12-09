from pathlib import Path

import yaml


class ConfigError(ValueError):
    pass


def load_profile(path: str | Path = "config/search_profile.yaml") -> dict:
    with open(path, encoding="utf-8") as f:
        profile = yaml.safe_load(f)
    validate_profile(profile)
    return profile


def validate_profile(p: dict) -> None:
    for key in ("titles", "locations", "scoring", "resume", "approval"):
        if key not in p:
            raise ConfigError(f"missing section: {key}")
    sc = p["scoring"]
    if not 0 <= sc["threshold"] <= 100:
        raise ConfigError("scoring.threshold must be between 0 and 100")
    ap = p["approval"]
    auto = ap.get("auto_apply_threshold", 0)
    if auto and not sc["threshold"] <= auto <= 100:
        raise ConfigError("approval.auto_apply_threshold must be 0 (off) or between scoring.threshold and 100")
    if ap.get("max_applies_per_day", 30) < 0:
        raise ConfigError("approval.max_applies_per_day must be >= 0")
    total = sum(sc["weights"].values())
    if abs(total - 1.0) > 1e-6:
        raise ConfigError(f"scoring.weights must sum to 1.0, got {total}")
    families = set(p["titles"])
    for k in ("one_page_families", "two_page_families"):
        unknown = set(p["resume"][k]) - families
        if unknown:
            raise ConfigError(f"resume.{k} has unknown families: {sorted(unknown)}")
    both = set(p["resume"]["one_page_families"]) & set(p["resume"]["two_page_families"])
    if both:
        raise ConfigError(f"families in both resume lists: {sorted(both)}")


def resume_base_for(profile: dict, family: str) -> str:
    if family in profile["resume"]["two_page_families"]:
        return "two_page"
    return "one_page"
