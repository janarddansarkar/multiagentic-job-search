# Job-hunting multi-agent system (Google ADK) · Phase 5

Phase 1 is the foundation: config, SQLite state, the status-based orchestrator, stub agents,
Gmail helper, fact bank and LaTeX resume build. No live job search or LLM calls yet.

## Setup (macOS)

```bash
cd job-agent
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env          # then edit .env
brew install tectonic         # LaTeX engine (or install MacTeX and use pdflatex)
python -m pytest -q           # expect 19 passed
python -m jobagent.demo       # four fake jobs through the whole lifecycle
```

## Gmail (one-time, about 10 minutes)

1. Google Cloud Console: create a project, enable the Gmail API.
2. OAuth consent screen: External, add your Gmail address as a test user.
3. Credentials: create an OAuth client ID of type Desktop app, download the JSON,
   save it as `secrets/credentials.json`.
4. Put your address in `.env` as `GMAIL_ADDRESS`, and set `APPROVAL_SECRET` to a long random string.
5. `python -m jobagent.agents.notifier.gmail_client send-test`, approve the browser prompt, then reply APPLY to the email
   and run `python -m jobagent.agents.notifier.gmail_client read-replies`. You should see a parsed APPLY decision.

Scopes are send and read-only. The app cannot delete or modify your mail.

## Your inputs

- `config/search_profile.yaml`: check titles, countries and the 80 threshold.
- `resume/`: put your two LaTeX files here as `resume_1page.tex` and `resume_2page.tex`.
- `data/fact_bank.yaml`: copy `data/fact_bank.example.yaml` and fill in real facts, one per achievement.

## Layout

- `jobagent/orchestrator/pipeline.py`  the orchestrator, itself an ADK `BaseAgent` (status router, gate, approval, retries, guardrails)
- `jobagent/agents/job_search/`  Job Search agent: `search.py`, `sources.py`, `filters.py`
- `jobagent/agents/jd_parser/`  JD Parser agent: `parser.py`
- `jobagent/agents/registry.py`  `build_agents()` assembles the ADK agents from what is configured; `agents/base.py` has `CodeAgent`; `agents/stubs.py` holds fixtures for the demo and tests
- `jobagent/db.py`, `statuses.py`  SQLite schema and the allowed status transitions
- `jobagent/gmail_client.py`, `approvals.py`, `tokens.py`  email and approval security
- `jobagent/resume_build.py`, `factbank.py`  resume PDF build, diff, claim check
- `tests/`  19 tests

## Not yet verified

`gmail_client.py` needs your credentials, so it has not been run. Everything else is covered by tests.

## Phase 2: real Job Search and JD Parser

```bash
python -m jobagent.run_discovery     # live: Greenhouse, Lever, Remotive, Adzuna (needs ADZUNA_* in .env)
```

- `agents/job_search/`: `sources.py` board clients, `search.py` dedupe + pre-filter, `filters.py` the rules.
- `agents/jd_parser/parser.py` is rule-based (no LLM): AI-keyword check, years gap, visa policy, skills, flags.
- `Orchestrator(stop_after=Status.PARSED)` parks eligible jobs in PARSED until the Phase 3 tailor exists.
- Edit `boards:` in `config/search_profile.yaml` to choose companies; a wrong slug is logged and skipped.
- `tests/test_phase2.py` runs on a fake network. `test_compile_and_diff` needs tectonic installed.

## Phase 3: Resume Tailor and Match Scorer

1. `cp resume/resume_1page.example.tex resume/resume_1page.tex` (and a 2-page copy), then paste in your real resume.
   Wrap the parts the tailor may rewrite in `%%TAILOR <id> bullets|paragraph [max=N]` ... `%%END`. Nothing else is touched.
2. `cp data/fact_bank.example.yaml data/fact_bank.yaml` and fill in real facts. Set `GOOGLE_API_KEY` in `.env`.
3. `python -m jobagent.run_discovery` now tailors and scores; jobs at or above the threshold wait in SCORED
   (Phase 4 sends the approval email), the rest become LOW_MATCH. It also resumes jobs parked in PARSED earlier.

- `agents/resume_tailor/`: Gemini rewrites only marked blocks. Each line must cite fact ids, numbers must appear in the
  cited facts, one retry with feedback, then bad lines are dropped and the master's lines kept. PDF, diff and claims
  land in `data/out/<job id>/`. One-page resumes that overflow fail (needs `pypdf`).
- `agents/match_scorer/`: skills, experience and nice-to-have are computed in code from the JD and fact bank;
  only role fit uses Gemini. Weights come from config.
- Not verified live: no Gemini call or LaTeX build was run. Tests use a fake LLM and fake compiler.

## Phase 4: Notifier (approval emails and replies)

```bash
python -m jobagent discovery   # daily: search, parse, tailor, score, email you the matches
python -m jobagent replies     # every 15 min: read APPLY/SKIP replies, close approvals older than 72h
```

- Needs Phase 3 setup plus the Gmail steps above (`GMAIL_ADDRESS`, `secrets/credentials.json`, a real `APPROVAL_SECRET`).
  Without Gmail it runs in Phase 3 mode; without a fact bank or Gemini key, Phase 2 mode.
- `agents/notifier/`: `notifier.py` composes the email (score breakdown, flags, posting link, resume diff, PDF attached)
  and polls replies; `mailbox.py` is the Gmail/fake switch; `gmail_client.py` and `approvals.py` moved here.
- A reply counts only if it is from your address, keeps the subject tag, passes the token check, and starts with
  APPLY or SKIP. If one job has both, SKIP wins. Replies older than 4 days are not read.
- The Applier is not built yet, so APPLY ends in NEEDS_MANUAL with the posting link in the status note. Nothing is
  ever submitted. `discovery` also pushes jobs parked in SCORED earlier into emails.
- Schedule the two commands with cron or launchd yourself; there is no scheduler yet.
- Not verified live: Gmail has still never been run with real credentials. Tests use a fake mailbox.

## Phase 5: Applier and Inbox Monitor

```bash
pip install playwright && playwright install chromium
cp data/applicant.example.yaml data/applicant.yaml     # your contact details and standing answers
python -m jobagent replies   # now also fills the application form for jobs you approved
python -m jobagent inbox     # hourly: emails you when a company you applied to sends an interview or assessment
```

- **DRY_RUN stays `true` by default**: the form is filled, a screenshot goes to `data/out/<job>/dry_run.png`, and nothing
  is submitted (status NEEDS_MANUAL). Look at a few screenshots before you set `DRY_RUN=false` in `.env`.
  `APPLY_HEADLESS=false` shows the browser window.
- `agents/applier/`: supports Greenhouse and Lever pages only; anything else goes to NEEDS_MANUAL with the link.
  It never guesses: a required field with no matching entry under `answers:` in `applicant.yaml` hands the job
  back to you listing the questions. CAPTCHA, no form found, or any browser error also hand back. `apply()` never
  raises, so the orchestrator cannot retry after a click on Submit and double-apply. If Submit was clicked but no
  confirmation page was seen, the note says it MAY have gone through.
- `agents/inbox_monitor/`: matches mail to jobs by company name in sender or subject, ignores auto-acknowledgements,
  labels rejection / assessment / interview. Interview and assessment send you an alert email.
- Verified: a real headless Chromium read, filled, and submitted a sample form I wrote. Not verified: any real Greenhouse
  or Lever page (field layouts differ, and Lever uses hCaptcha so expect many NEEDS_MANUAL), or Gmail.

## Built on Google ADK

Every agent is an ADK agent, and everything runs through the ADK `Runner`:

- `Orchestrator` is a custom `BaseAgent` whose `sub_agents` are the others. It invokes each with `agent.run_async(ctx)`
  and exchanges data through session state (`<agent>_input` / `<agent>_output`). Each step streams out as ADK events.
- **Resume Tailor** and **Match Scorer** are custom `BaseAgent`s that run an inner `LlmAgent` (`tailor_llm`,
  `role_fit_llm`) with a pydantic `output_schema`. The model is `GEMINI_MODEL`. The checks around the LLM (fact ids,
  numbers, page count, weights) stay in code and run on its structured output.
- Job Search, JD Parser, Notifier, Reply Poller, Alerter, Applier and Inbox Monitor are `CodeAgent`s: ADK agents that
  run plain Python in a worker thread (HTTP, Gmail and sync Playwright block).
- Deliberately not an LLM: the routing. Which agent runs next is decided by the job's status in code.
- `Orchestrator.run()` is the async entry (`Runner` + `InMemorySessionService`); `run_sync()` and `run_discovery()` etc.
  wrap it. Job state lives in SQLite, not in the ADK session.
- Not wired up: `adk web` / `adk run` (no `root_agent` module), and ADK session persistence.

## Local model (Ollama)

Set `LLM_PROVIDER=ollama` and `OLLAMA_MODEL=<name>` in `.env` (or pick it on the setup page, Details step) to run the
Resume Tailor and Match Scorer on a local model instead of Gemini; no API key is needed. The model must be pulled
(`ollama pull qwen3:14b`) and `ollama serve` running. Output is constrained to the same JSON schemas, but small models
make more claim-check failures, so check the diffs. Verified with qwen2.5:3b on a toy schema only.

## Setup page (one place for all inputs)

```bash
python -m jobagent setup     # opens http://127.0.0.1:8765
```

1. **Details**: contact info, standing form answers, Gemini key and Gmail address.
2. **Resume**: upload a PDF, .tex, .txt or .md. It is read locally; contact info, skills, suggested titles and one draft
   fact per bullet are extracted by rules (no LLM). A text PDF works for keywords, but tailored PDFs still need the LaTeX
   master with `%%TAILOR` markers.
3. **Keywords**: edit titles, AI keywords, locations, company boards and the fact bank. Untick any fact that is not true.
4. **Launch**: writes `config/search_profile.yaml` (old copy kept as `.bak`; YAML comments are not preserved),
   `data/applicant.yaml`, `data/fact_bank.yaml` and `.env` (mode 600, a random `APPROVAL_SECRET` is generated if still
   the default), then runs discovery in the background. Dry run is on by default.

It binds to localhost only and refuses other Host/Origin headers. Gmail OAuth (`secrets/credentials.json`) is still a
manual step. Not verified: a full launch against live job boards and Gemini; the page was exercised with tests and a
local request only.

## Auto-apply and the daily summary

- `approval.auto_apply_threshold` (default 75): a job scoring at least this, with no flags from the JD parser, is applied
  to without waiting for your reply. Jobs between `scoring.threshold` (60) and this still email you for APPLY/SKIP.
  Set it to 0 to always ask. `approval.max_applies_per_day` (30) is a hard cap on real submissions per day (IST).
- Nothing is actually submitted while `DRY_RUN=true` (the default). Set `DRY_RUN=false` in `.env` when you trust it.
- `python -m jobagent report` emails you the day's summary: jobs applied with match %, anything that needs you, and
  jobs still waiting for your reply.

Suggested crontab (`crontab -e`; adjust the path, times are your Mac's local time):

```
0  8 * * *    cd /path/to/job-multiagent && .venv/bin/python -m jobagent discovery
*/15 * * * *  cd /path/to/job-multiagent && .venv/bin/python -m jobagent replies
0  * * * *    cd /path/to/job-multiagent && .venv/bin/python -m jobagent inbox
0 20 * * *    cd /path/to/job-multiagent && .venv/bin/python -m jobagent report
```
