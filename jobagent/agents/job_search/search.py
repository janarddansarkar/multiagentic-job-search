"""Job Search agent: pulls every configured source, dedupes, assigns a family, applies the cheap pre-filter."""
import logging
import os

from . import sources
from ...db import job_id_for
from .filters import prefilter

log = logging.getLogger("search")


class JobSearcher:
    def __init__(self, profile: dict, fetch=sources.http_get_json, env=None):
        self.profile, self.fetch = profile, fetch
        self.env = os.environ if env is None else env
        self.errors: list[str] = []
        self.stats: dict[str, int] = {}

    def _collect(self) -> list[dict]:
        boards = self.profile.get("boards", {})
        loc = self.profile["locations"]
        raw: list[dict] = []
        for name in self.profile.get("sources", []):
            try:
                if name == "greenhouse":
                    raw += sources.greenhouse(self.fetch, boards.get("greenhouse", []))
                elif name == "lever":
                    raw += sources.lever(self.fetch, boards.get("lever", []))
                elif name == "remotive":
                    raw += sources.remotive(self.fetch, boards.get("remotive", {}).get("queries", []))
                elif name == "adzuna":
                    app_id, app_key = self.env.get("ADZUNA_APP_ID"), self.env.get("ADZUNA_APP_KEY")
                    if not (app_id and app_key):
                        self.errors.append("adzuna skipped: ADZUNA_APP_ID / ADZUNA_APP_KEY not set")
                        continue
                    cfg = boards.get("adzuna", {})
                    countries = ["in"] + [c.lower() for c in loc["abroad"]["countries"]]
                    raw += sources.adzuna(self.fetch, app_id, app_key, countries, cfg.get("queries", []),
                                          [c for c in loc["india_onsite_or_hybrid"] if c != "Bengaluru"],
                                          cfg.get("max_days_old", 2))
                else:
                    self.errors.append(f"unknown source: {name}")
            except Exception as e:  # noqa: BLE001 - one broken source must not stop the run
                self.errors.append(f"{name} failed: {e}")
                log.warning("%s failed: %s", name, e)
        return raw

    def search(self, profile: dict | None = None) -> list[dict]:
        self.errors, seen, kept = [], set(), []
        stats = dict(fetched=0, duplicate=0, not_target_title=0, prefiltered=0, passed=0)
        for job in self._collect():
            stats["fetched"] += 1
            if not job.get("url"):
                continue
            jid = job_id_for(job["url"])
            if jid in seen:
                stats["duplicate"] += 1
                continue
            seen.add(jid)
            family, reject = prefilter(job, self.profile)
            if family is None:
                stats["not_target_title"] += 1
                continue
            job["family"] = family
            if reject:
                job["prefilter_reject"] = reject
                stats["prefiltered"] += 1
            else:
                stats["passed"] += 1
            kept.append(job)
        self.stats = stats
        log.info("search stats: %s", stats)
        return kept
