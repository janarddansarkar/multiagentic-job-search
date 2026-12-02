"""Applier agent: fills the ATS form in a browser. Supports Greenhouse and Lever pages.

Safety rules
- The orchestrator only calls this after your APPLY reply. DRY_RUN (default true) fills the form, screenshots
  it, and does NOT submit.
- Never guesses: a required field with no answer in applicant.yaml hands the job back as NEEDS_MANUAL.
- CAPTCHA, unknown ATS, no form, or any browser error also hand back to you.
- apply() never raises: the orchestrator retries a raising agent, and a retry after a click on Submit could
  send the application twice.
"""
import re
from pathlib import Path

from .form import plan

ATS_HOSTS = {"greenhouse": re.compile(r"(boards|job-boards)\.greenhouse\.io"), "lever": re.compile(r"jobs\.lever\.co")}


def detect_ats(url: str) -> str | None:
    return next((name for name, pat in ATS_HOSTS.items() if pat.search(url or "")), None)


def apply_url(url: str, ats: str) -> str:
    url = url.split("#")[0].split("?")[0]
    return url.rstrip("/") + "/apply" if ats == "lever" and not url.rstrip("/").endswith("/apply") else url


class Applier:
    def __init__(self, applicant: dict, driver_factory, out_dir="data/out"):
        self.applicant, self.driver_factory, self.out_dir = applicant, driver_factory, Path(out_dir)

    def apply(self, job: dict, resume: dict, dry_run: bool) -> dict:
        ats = detect_ats(job["url"])
        if not ats:
            return self._manual("unsupported", f"no automation for this site: apply yourself at {job['url']}")
        pdf = (resume or {}).get("pdf_path")
        if not pdf or not Path(pdf).exists():
            return self._manual(ats, f"tailored resume PDF missing: apply yourself at {job['url']}")
        driver, submitted = None, False
        try:
            driver = self.driver_factory()
            driver.open(apply_url(job["url"], ats))
            fields = driver.fields()
            if not fields:
                return self._manual(ats, f"no application form found on the page: apply yourself at {job['url']}")
            actions, unanswered = plan(fields, self.applicant, str(pdf))
            if unanswered:
                return self._manual(ats, "needs your answers (add them under `answers:` in data/applicant.yaml): "
                                         + "; ".join(unanswered) + f". Posting: {job['url']}")
            if driver.has_captcha():
                return self._manual(ats, f"CAPTCHA detected, paused: apply yourself at {job['url']}")
            for a in actions:
                {"fill": driver.fill, "choose": driver.choose, "upload": driver.upload,
                 "check": lambda f, v: driver.check(f)}[a["op"]](a["field"], a["value"])
            if driver.has_captcha():
                return self._manual(ats, f"CAPTCHA appeared, paused: apply yourself at {job['url']}")
            if dry_run:
                shot = self._screenshot(driver, job["id"])
                return {"outcome": "DRY_RUN", "ats": ats,
                        "note": f"dry run: {len(actions)} fields filled, not submitted" + (f", screenshot {shot}" if shot else "")}
            submitted = True
            driver.submit()
            if driver.confirmed():
                return {"outcome": "APPLIED", "ats": ats, "note": "submitted, confirmation page seen"}
            return self._manual(ats, "clicked Submit but saw no confirmation. It MAY have been submitted: "
                                     f"check your email and {job['url']} before applying again")
        except Exception as e:  # noqa: BLE001 - see module docstring
            if submitted:
                return self._manual(ats, f"error after clicking Submit ({e}). It MAY have been submitted: check before retrying")
            return self._manual(ats, f"browser error ({type(e).__name__}: {e}): apply yourself at {job['url']}")
        finally:
            if driver:
                driver.close()

    def _screenshot(self, driver, job_id) -> str | None:
        try:
            path = self.out_dir / job_id / "dry_run.png"
            path.parent.mkdir(parents=True, exist_ok=True)
            driver.screenshot(path)
            return str(path)
        except Exception:  # noqa: BLE001
            return None

    @staticmethod
    def _manual(ats: str, note: str) -> dict:
        return {"outcome": "NEEDS_MANUAL", "ats": ats, "note": note}


class ManualApplier:
    """Used until data/applicant.yaml exists: never opens a browser, hands every approved job back with the link."""

    def apply(self, job: dict, resume: dict, dry_run: bool) -> dict:
        return {"outcome": "NEEDS_MANUAL", "ats": "none",
                "note": f"Applier not configured (no data/applicant.yaml): apply yourself at {job['url']}"}
