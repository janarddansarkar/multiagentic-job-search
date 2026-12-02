"""Job board clients. Each returns normalized dicts:
source, title, company, location, url, description, plus optional remote / country /
candidate_required_location / description_truncated.

`fetch(url, params) -> parsed JSON` is injectable so tests never touch the network.
"""
import json
import logging
import ssl
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from ...text import clean_html

try:  # python.org builds on macOS ship without CA certs; certifi fixes that
    import certifi
    _CTX = ssl.create_default_context(cafile=certifi.where())
except ImportError:  # pragma: no cover
    _CTX = None

log = logging.getLogger("sources")
MAX_DESC = 15000


def http_get_json(url: str, params: dict | None = None, timeout: int = 20):
    if params:
        url += ("&" if "?" in url else "?") + urlencode(params)
    req = Request(url, headers={"User-Agent": "jobagent/0.2", "Accept": "application/json"})
    with urlopen(req, timeout=timeout, context=_CTX) as resp:  # noqa: S310 - fixed https endpoints
        return json.load(resp)


def greenhouse(fetch, slugs: list[str]) -> list[dict]:
    out = []
    for slug in slugs:
        try:
            data = fetch(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs", {"content": "true"})
        except Exception as e:  # noqa: BLE001
            log.warning("greenhouse/%s failed: %s", slug, e)
            continue
        for j in data.get("jobs", []):
            out.append({
                "source": "greenhouse", "title": j.get("title", ""),
                "company": j.get("company_name") or slug, "url": j.get("absolute_url", ""),
                "location": (j.get("location") or {}).get("name", ""),
                "description": clean_html(j.get("content"))[:MAX_DESC],
            })
    return out


def lever(fetch, slugs: list[str]) -> list[dict]:
    out = []
    for slug in slugs:
        try:
            data = fetch(f"https://api.lever.co/v0/postings/{slug}", {"mode": "json"})
        except Exception as e:  # noqa: BLE001
            log.warning("lever/%s failed: %s", slug, e)
            continue
        for j in data:
            cats = j.get("categories") or {}
            lists = "\n".join(f"{x.get('text', '')}\n{clean_html(x.get('content'))}" for x in j.get("lists", []))
            desc = "\n".join(filter(None, [j.get("descriptionPlain"), lists, j.get("additionalPlain")]))
            out.append({
                "source": "lever", "title": j.get("text", ""), "company": slug,
                "url": j.get("hostedUrl", ""),
                "location": "; ".join(cats.get("allLocations") or [cats.get("location", "")]),
                "remote": j.get("workplaceType") == "remote",
                "description": desc[:MAX_DESC],
            })
    return out


def remotive(fetch, queries: list[str]) -> list[dict]:
    out = []
    for q in queries:
        try:
            data = fetch("https://remotive.com/api/remote-jobs", {"search": q})
        except Exception as e:  # noqa: BLE001
            log.warning("remotive/%s failed: %s", q, e)
            continue
        for j in data.get("jobs", []):
            out.append({
                "source": "remotive", "title": j.get("title", ""), "company": j.get("company_name", ""),
                "url": j.get("url", ""), "location": "Remote", "remote": True,
                "candidate_required_location": j.get("candidate_required_location", ""),
                "description": clean_html(j.get("description"))[:MAX_DESC],
            })
    return out


def adzuna(fetch, app_id: str, app_key: str, countries: list[str], queries: list[str],
           india_cities: list[str], max_days_old: int = 2) -> list[dict]:
    """Adzuna returns only a snippet of each description, so those jobs are flagged as truncated."""
    out = []
    for cc in countries:
        wheres = india_cities if cc == "in" else [None]
        for where in wheres:
            for q in queries:
                params = {"app_id": app_id, "app_key": app_key, "what": q, "results_per_page": 50,
                          "max_days_old": max_days_old, "content-type": "application/json"}
                if where:
                    params["where"] = where
                try:
                    data = fetch(f"https://api.adzuna.com/v1/api/jobs/{cc}/search/1", params)
                except Exception as e:  # noqa: BLE001
                    log.warning("adzuna/%s/%s failed: %s", cc, q, e)
                    continue
                for j in data.get("results", []):
                    out.append({
                        "source": "adzuna", "title": j.get("title", ""),
                        "company": (j.get("company") or {}).get("display_name", ""),
                        "url": j.get("redirect_url", ""),
                        "location": (j.get("location") or {}).get("display_name", ""),
                        "country": cc.upper(), "description": clean_html(j.get("description")),
                        "description_truncated": True,
                    })
    return out
