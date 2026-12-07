"""python -m jobagent setup  ->  http://127.0.0.1:8765

Steps: details -> resume -> verify keywords -> launch. Writes the same files the CLI reads
(config/search_profile.yaml, data/applicant.yaml, data/fact_bank.yaml, resume/, .env), then runs discovery.
Local only: binds to 127.0.0.1 and rejects foreign Host headers.
"""
import os
import re
import secrets
import shutil
import threading
from pathlib import Path

import yaml
from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse

from ..config import ConfigError, validate_profile
from ..llm import list_ollama_models
from ..factbank import FactBankError, load_fact_bank
from . import extract

STATIC = Path(__file__).parent / "static"
ENV_KEYS = ("GOOGLE_API_KEY", "GMAIL_ADDRESS", "LLM_PROVIDER", "OLLAMA_MODEL")
MAX_UPLOAD = 5 * 1024 * 1024


def _read_yaml(p: Path) -> dict:
    return (yaml.safe_load(p.read_text(encoding="utf-8")) or {}) if p.exists() else {}


def _dump(p: Path, data: dict, header: str = "") -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(header + yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=120), encoding="utf-8")


def _clean(items) -> list[str]:
    seen, out = set(), []
    for i in items or []:
        i = str(i).strip()
        if i and i.lower() not in seen:
            seen.add(i.lower())
            out.append(i)
    return out


def update_env(path: Path, values: dict[str, str]) -> None:
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else \
        (Path(str(path) + ".example").read_text(encoding="utf-8").splitlines() if Path(str(path) + ".example").exists() else [])
    values = {k: v for k, v in values.items() if v}
    for k, v in values.items():
        if re.search(r"[\r\n]", v):
            raise ValueError(f"{k} must be a single line")
    for i, line in enumerate(lines):
        k = line.split("=", 1)[0].strip()
        if k in values:
            lines[i] = f"{k}={values.pop(k)}"
    lines += [f"{k}={v}" for k, v in values.items()]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    path.chmod(0o600)


def _env_value(env: str, k: str) -> str:
    m = re.search(rf"^{k}=(\S*)", env, re.M)
    return m.group(1) if m else os.environ.get(k, "")


def current_state(root: Path) -> dict:
    prof = _read_yaml(root / "config/search_profile.yaml")
    app = _read_yaml(root / "data/applicant.yaml") or _read_yaml(root / "data/applicant.example.yaml")
    facts = (_read_yaml(root / "data/fact_bank.yaml").get("facts") or [])
    env = (root / ".env").read_text(encoding="utf-8") if (root / ".env").exists() else ""
    has = lambda k: bool(re.search(rf"^{k}=\S", env, re.M)) or bool(os.environ.get(k))
    loc = prof.get("locations", {})
    return {
        "applicant": app, "facts": facts,
        "profile": {
            "titles": prof.get("titles", {}), "ai_keywords": prof.get("ai_keywords", []),
            "exclude_title_words": prof.get("exclude_title_words", []),
            "min_years": prof.get("candidate", {}).get("min_years_experience", 0),
            "india": loc.get("india_onsite_or_hybrid", []),
            "remote": loc.get("remote", {}).get("allowed", True),
            "abroad": loc.get("abroad", {}).get("countries", []),
            "visa": loc.get("abroad", {}).get("require_visa_sponsorship", True),
            "threshold": prof.get("scoring", {}).get("threshold", 80),
            "greenhouse": prof.get("boards", {}).get("greenhouse", []),
            "lever": prof.get("boards", {}).get("lever", []),
            "adzuna_queries": prof.get("boards", {}).get("adzuna", {}).get("queries", []),
        },
        "env": {k: has(k) for k in ENV_KEYS},
        "llm": {"provider": _env_value(env, "LLM_PROVIDER") or "gemini", "ollama_model": _env_value(env, "OLLAMA_MODEL"),
                "ollama_models": list_ollama_models()},
        "resume_files": sorted(p.name for p in (root / "resume").glob("*") if p.is_file()) if (root / "resume").exists() else [],
    }


def save_setup(root: Path, payload: dict) -> dict:
    """Validates everything first, then writes. Returns what was written."""
    prof_path = root / "config/search_profile.yaml"
    prof = _read_yaml(prof_path)
    p = payload.get("profile", {})
    prof["titles"] = {f: _clean(p.get("titles", {}).get(f, prof["titles"][f])) for f in prof["titles"]}
    if not any(prof["titles"].values()):
        raise ValueError("Add at least one job title.")
    prof["ai_keywords"] = _clean(p.get("ai_keywords")) or prof.get("ai_keywords", [])
    prof["exclude_title_words"] = _clean(p.get("exclude_title_words"))
    prof.setdefault("candidate", {})["min_years_experience"] = int(p.get("min_years") or 0)
    loc = prof.setdefault("locations", {})
    loc["india_onsite_or_hybrid"] = _clean(p.get("india"))
    loc.setdefault("remote", {})["allowed"] = bool(p.get("remote"))
    ab = loc.setdefault("abroad", {})
    ab["countries"] = [c.upper() for c in _clean(p.get("abroad"))]
    ab["require_visa_sponsorship"] = bool(p.get("visa"))
    prof.setdefault("scoring", {})["threshold"] = float(p.get("threshold", 80))
    b = prof.setdefault("boards", {})
    b["greenhouse"], b["lever"] = _clean(p.get("greenhouse")), _clean(p.get("lever"))
    b.setdefault("adzuna", {})["queries"] = _clean(p.get("adzuna_queries"))
    validate_profile(prof)

    app = payload.get("applicant", {})
    for k in ("first_name", "last_name", "email", "phone", "location"):
        if not str(app.get(k, "")).strip():
            raise ValueError(f"Applicant {k.replace('_', ' ')} is required.")
    app["answers"] = [a for a in app.get("answers", []) if str(a.get("match", "")).strip() and "answer" in a]
    for a in app["answers"]:
        try:
            re.compile(a["match"])
        except re.error as e:
            raise ValueError(f"Standing answer pattern {a['match']!r} is not a valid regex: {e}")

    facts = [f for f in payload.get("facts", []) if str(f.get("text", "")).strip()]
    for f in facts:
        f["skills"] = _clean(f.get("skills"))
        f["source"] = str(f.get("source") or "Resume").strip()
        f["text"] = str(f["text"]).strip()
    # reuse the real loader so the page cannot write a bank the pipeline would reject
    tmp = root / "data/.fact_bank.check.yaml"
    _dump(tmp, {"facts": facts})
    try:
        load_fact_bank(tmp)
    except FactBankError:
        tmp.unlink()
        raise
    tmp.unlink()

    if prof_path.exists():
        shutil.copy(prof_path, prof_path.with_suffix(".yaml.bak"))
    _dump(prof_path, prof, "# Written by `python -m jobagent setup`. Previous copy: search_profile.yaml.bak\n")
    _dump(root / "data/applicant.yaml", app)
    if facts:
        _dump(root / "data/fact_bank.yaml", {"facts": facts})
    env = {k: str(payload.get("env", {}).get(k, "")).strip() for k in ENV_KEYS}
    cur = (root / ".env").read_text(encoding="utf-8") if (root / ".env").exists() else ""
    if not re.search(r"^APPROVAL_SECRET=(?!change-me)\S", cur, re.M):
        env["APPROVAL_SECRET"] = secrets.token_urlsafe(32)
    update_env(root / ".env", env)
    return {"facts": len(facts), "titles": sum(len(v) for v in prof["titles"].values())}


class Runner:
    """One discovery run at a time, in a background thread. The orchestrator still gates every application on
    your emailed APPLY reply; DRY_RUN decides whether approved forms are submitted."""

    def __init__(self):
        self.lock = threading.Lock()
        self.state = {"running": False, "mode": None, "log": [], "error": None, "jobs": []}

    def start(self, dry_run: bool) -> None:
        if not self.lock.acquire(blocking=False):
            raise RuntimeError("A run is already in progress.")
        self.state = {"running": True, "mode": None, "log": [], "error": None, "jobs": []}
        threading.Thread(target=self._run, args=(dry_run,), daemon=True).start()

    def _run(self, dry_run: bool):
        log = self.state["log"]
        try:
            os.environ["DRY_RUN"] = "true" if dry_run else "false"
            from .. import db
            from ..runtime import build
            from ..statuses import Status

            orch, mode = build()
            self.state["mode"] = mode
            log.append(f"Mode {mode}; DRY_RUN={'true' if dry_run else 'false'}")
            events = orch.run_discovery() + (orch.resume_pending() if mode != "phase2" else [])
            searcher = orch.agents["job_search"].impl
            log.append(f"Search stats: {searcher.stats}")
            log += [f"Source problem: {e}" for e in searcher.errors]
            for e in events:
                if e.get("note"):
                    log.append(f"{e['agent']}: {e['note']}")
            for job in db.jobs_with_status(orch.conn, orch.stop_after or Status.AWAITING_APPROVAL):
                sc = db.get_score(orch.conn, job["id"])
                self.state["jobs"].append({"title": job["title"], "company": job["company"], "status": job["status"],
                                           "score": sc["total"] if sc else None, "url": job.get("url", "")})
            log.append("Done.")
        except Exception as e:  # surface to the page; never crash the server thread silently
            self.state["error"] = f"{type(e).__name__}: {e}"
        finally:
            self.state["running"] = False
            self.lock.release()


def create_app(root: str | Path = ".") -> FastAPI:
    root = Path(root)
    app = FastAPI(title="Job agent setup", docs_url=None, redoc_url=None)
    runner = Runner()

    @app.middleware("http")
    async def local_only(request: Request, call_next):
        host = (request.headers.get("host") or "").split(":")[0]
        origin = request.headers.get("origin")
        if host not in ("127.0.0.1", "localhost") or (origin and (origin.split("//")[-1].split(":")[0] not in ("127.0.0.1", "localhost"))):
            return JSONResponse({"error": "local access only"}, status_code=403)
        return await call_next(request)

    @app.get("/")
    def index():
        return FileResponse(STATIC / "index.html")

    @app.get("/api/state")
    def state():
        return current_state(root)

    @app.post("/api/resume")
    async def resume(file: UploadFile = File(...)):
        data = await file.read(MAX_UPLOAD + 1)
        if len(data) > MAX_UPLOAD:
            raise HTTPException(413, "File over 5 MB")
        ext = Path(file.filename or "").suffix.lower()
        try:
            result = extract.analyse(file.filename or "", data)
        except ValueError as e:
            raise HTTPException(400, str(e))
        # fixed names only: the upload never chooses a path
        (root / "resume").mkdir(exist_ok=True)
        (root / "resume" / f"uploaded_resume{ext}").write_bytes(data)
        result["saved_as"] = f"resume/uploaded_resume{ext}"
        return result

    @app.post("/api/save")
    async def save(request: Request):
        try:
            return save_setup(root, await request.json())
        except (ValueError, ConfigError, FactBankError, KeyError) as e:
            raise HTTPException(400, str(e))

    @app.post("/api/launch")
    async def launch(request: Request):
        body = await request.json()
        try:
            runner.start(dry_run=bool(body.get("dry_run", True)))
        except RuntimeError as e:
            raise HTTPException(409, str(e))
        return {"started": True}

    @app.get("/api/run")
    def run_status():
        return runner.state

    return app


def main(port: int = 8765) -> int:
    import threading as t
    import webbrowser

    import uvicorn

    url = f"http://127.0.0.1:{port}"
    print(f"Setup page: {url}  (Ctrl+C to stop)")
    t.Timer(1.0, lambda: webbrowser.open(url)).start()
    uvicorn.run(create_app("."), host="127.0.0.1", port=port, log_level="warning")
    return 0
