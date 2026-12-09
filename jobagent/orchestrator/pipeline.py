"""The orchestrator, as a Google ADK custom agent (code, no LLM).

It reads a job's status and invokes the matching sub-agent through ADK (`agent.run_async(ctx)`), passing inputs and
reading results through session state. Everything it does streams out as ADK events. The LLM work happens inside
the Resume Tailor and Match Scorer agents, which are ADK LlmAgents.

Run a task with the ADK Runner via run() / run_sync(); the sync helpers below (run_discovery() and friends) exist
for the CLI and tests.
"""
import asyncio
import datetime as dt
import logging
import uuid
from typing import Any, AsyncGenerator

from google.adk.agents import BaseAgent
from google.adk.agents.invocation_context import InvocationContext
from google.adk.events import Event
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types
from pydantic import ConfigDict, PrivateAttr

from .. import db
from ..agents.base import state_event, text_event
from ..agents.registry import wrap_impl
from ..statuses import TERMINAL, Status
from ..tokens import make_token, verify

log = logging.getLogger("orchestrator")
APP_NAME = "jobagent"


class Guardrail(Exception):
    """Raised when something would break a safety rule (for example applying without approval)."""


class Orchestrator(BaseAgent):
    model_config = ConfigDict(arbitrary_types_allowed=True)
    conn: Any = None
    agents: dict[str, Any] = {}
    profile: dict = {}
    secret: str = ""
    dry_run: bool = True
    retries: int = 2
    stop_after: Any = None  # park jobs at this status (used while later agents are not configured)
    threshold: float = 80
    events: list = []
    _result: Any = PrivateAttr(default=None)
    _outbox: list = PrivateAttr(default_factory=list)
    _alerts: list = PrivateAttr(default_factory=list)
    _status: Any = PrivateAttr(default=None)

    def __init__(self, conn, agents, profile: dict, secret: str, dry_run: bool = True, retries: int = 2,
                 stop_after: Status | None = None):
        """agents: dict of ADK agents from registry.build_agents, or any object with the old agent methods."""
        agents = agents if isinstance(agents, dict) else wrap_impl(agents)
        super().__init__(name="orchestrator", description="Routes each job through the agents by status.",
                         sub_agents=list(agents.values()), conn=conn, agents=agents, profile=profile, secret=secret,
                         dry_run=dry_run, retries=retries, stop_after=stop_after,
                         threshold=profile["scoring"]["threshold"], events=[])

    # ---- ADK entry point ----------------------------------------------
    async def _run_async_impl(self, ctx: InvocationContext) -> AsyncGenerator[Event, None]:
        state = ctx.session.state
        task = state.get("task", "discovery")
        start = len(self.events)
        self._alerts = []
        if task == "discovery":
            gen, result = self._discovery(ctx), lambda: self.events[start:]
        elif task == "replies":
            gen, result = self._replies(ctx), lambda: self.events[start:]
        elif task == "inbox":
            gen, result = self._inbox(ctx), lambda: self._alerts
        elif task == "resume":
            gen, result = self._resume(ctx), lambda: self.events[start:]
        elif task == "advance":
            gen, result = self._advance(ctx, state["job_id"]), lambda: self._status
        else:
            raise ValueError(f"unknown task: {task}")
        async for ev in gen:
            yield ev
        for ev in self._drain():
            yield ev
        self._result = result()
        yield text_event(self.name, f"task={task}; {len(self.events) - start} events")

    # ---- running it ----------------------------------------------------
    async def run(self, task: str = "discovery", **state):
        svc = InMemorySessionService()
        sid = uuid.uuid4().hex
        await svc.create_session(app_name=APP_NAME, user_id="local", session_id=sid, state={"task": task, **state})
        runner = Runner(agent=self, app_name=APP_NAME, session_service=svc)
        async for _ in runner.run_async(user_id="local", session_id=sid,
                                        new_message=types.Content(role="user", parts=[types.Part(text=task)])):
            pass
        return self._result

    def run_sync(self, task: str = "discovery", **state):
        return asyncio.run(self.run(task, **state))

    def run_discovery(self) -> list[dict]:
        return self.run_sync("discovery")

    def process_replies(self) -> list[dict]:
        return self.run_sync("replies")

    def run_inbox_monitor(self) -> list[dict]:
        return self.run_sync("inbox")

    def resume_pending(self) -> list[dict]:
        return self.run_sync("resume")

    def advance(self, job_id: str) -> Status:
        return self.run_sync("advance", job_id=job_id)

    # ---- helpers -------------------------------------------------------
    def _emit(self, job_id, agent, note, to=None):
        ev = {"job_id": job_id, "agent": agent, "status": to.value if to else None, "note": note}
        self.events.append(ev)
        self._outbox.append(text_event(self.name, f"{job_id} | {agent} | {ev['status']} | {note}"))
        log.info("%s | %s | %s | %s", job_id, agent, ev["status"], note)

    def _move(self, job_id, to: Status, agent: str, note: str = ""):
        db.set_status(self.conn, job_id, to, note)
        self._emit(job_id, agent, note, to)

    def _drain(self) -> list[Event]:
        out, self._outbox = self._outbox, []
        return out

    async def _invoke(self, ctx, key: str, args: list, out: list) -> AsyncGenerator[Event, None]:
        """Run one sub-agent through ADK, with retries. Appends its result to `out`."""
        agent = self.agents[key]
        last = None
        for attempt in range(self.retries + 1):
            yield state_event(self.name, {f"{agent.name}_input": args, f"{agent.name}_output": None})
            try:
                async for ev in agent.run_async(ctx):
                    yield ev
                out.append(ctx.session.state.get(f"{agent.name}_output"))
                return
            except Exception as e:  # noqa: BLE001 - agents may raise anything
                last = e
                log.warning("%s failed (attempt %d): %s", key, attempt + 1, e)
        raise RuntimeError(f"{key} failed after {self.retries + 1} attempts: {last}")

    # ---- entry point 1: daily discovery run ----------------------------
    async def _discovery(self, ctx):
        out: list = []
        async for ev in self._invoke(ctx, "job_search", [self.profile], out):
            yield ev
        for job in out[0] or []:
            job_id, created = db.upsert_new_job(self.conn, job)
            if not created:
                continue  # dedupe: seen before
            self._emit(job_id, "Job Search", f"new job: {job.get('title')} @ {job.get('company')}", Status.NEW)
            if job.get("prefilter_reject"):
                self._move(job_id, Status.FILTERED, "Job Search", job["prefilter_reject"])
                continue
            async for ev in self._advance(ctx, job_id):
                yield ev

    async def _resume(self, ctx):
        """Push jobs parked mid-pipeline (for example in PARSED after an earlier run) forward again."""
        for status in (Status.NEW, Status.PARSED, Status.TAILORED, Status.SCORED):
            for job in db.jobs_with_status(self.conn, status):
                async for ev in self._advance(ctx, job["id"]):
                    yield ev

    # ---- the routing table ---------------------------------------------
    async def _advance(self, ctx, job_id: str):
        steps = {
            Status.NEW: self._step_new,
            Status.PARSED: self._step_parsed,
            Status.TAILORED: self._step_tailored,
            Status.SCORED: self._step_scored,
            Status.APPROVED: self._step_approved,
        }
        while True:
            for ev in self._drain():
                yield ev
            status = db.get_status(self.conn, job_id)
            self._status = status
            step = steps.get(status)
            if status == Status.SCORED and self.stop_after == Status.SCORED:
                if self._low_match(job_id):
                    continue  # moved to LOW_MATCH; loop ends on the terminal state
                return  # at or above threshold: wait here for the notifier
            if step is None or status in TERMINAL or status == self.stop_after:
                return  # AWAITING_APPROVAL, APPLIED and terminal states stop here
            try:
                async for ev in step(ctx, job_id):
                    yield ev
            except Guardrail:
                raise
            except Exception as e:  # noqa: BLE001
                self._move(job_id, Status.ERROR, "Orchestrator", str(e))
                self._status = Status.ERROR
                for ev in self._drain():
                    yield ev
                return

    def _job(self, job_id):
        return db.get_job(self.conn, job_id)

    async def _step_new(self, ctx, job_id):
        out: list = []
        async for ev in self._invoke(ctx, "jd_parser", [self._job(job_id)], out):
            yield ev
        parsed = out[0]
        db.save_parsed(self.conn, job_id, parsed)
        if not parsed.get("eligible", True):
            self._move(job_id, Status.FILTERED, "JD Parser", parsed.get("reason", "not eligible"))
        else:
            self._move(job_id, Status.PARSED, "JD Parser", parsed.get("summary", ""))

    async def _step_parsed(self, ctx, job_id):
        out: list = []
        async for ev in self._invoke(ctx, "resume_tailor", [self._job(job_id), db.get_parsed(self.conn, job_id)], out):
            yield ev
        db.save_resume_version(self.conn, job_id, out[0])
        self._move(job_id, Status.TAILORED, "Resume Tailor", f"base={out[0].get('base')}")

    async def _step_tailored(self, ctx, job_id):
        out: list = []
        args = [self._job(job_id), db.get_parsed(self.conn, job_id), db.get_resume(self.conn, job_id)]
        async for ev in self._invoke(ctx, "match_scorer", args, out):
            yield ev
        db.save_score(self.conn, job_id, out[0])
        self._move(job_id, Status.SCORED, "Match Scorer", f"score={out[0]['total']}")

    def _low_match(self, job_id) -> bool:
        score = db.get_score(self.conn, job_id)
        if score["total"] < self.threshold:
            self._move(job_id, Status.LOW_MATCH, "Orchestrator", f"{score['total']} < {self.threshold}, no email")
            return True
        return False

    def _auto_ok(self, job_id, score) -> bool:
        """Auto-apply only for a strong match with no open flags, a working Applier, and room under the daily cap."""
        ap = self.profile["approval"]
        auto = ap.get("auto_apply_threshold", 0)
        if not auto or score["total"] < auto or "applier" not in self.agents:
            return False
        if (db.get_parsed(self.conn, job_id) or {}).get("flags"):
            return False  # something needs your eyes (for example unclear visa policy): ask first
        tz = dt.timezone(dt.timedelta(hours=5, minutes=30)) if self.profile.get("schedule", {}).get("timezone") == "Asia/Kolkata" else dt.timezone.utc
        midnight = dt.datetime.now(tz).replace(hour=0, minute=0, second=0, microsecond=0).astimezone(dt.timezone.utc)
        return db.count_submitted_since(self.conn, midnight.isoformat(timespec="seconds")) < ap.get("max_applies_per_day", 30)

    async def _step_scored(self, ctx, job_id):
        score = db.get_score(self.conn, job_id)
        if self._low_match(job_id):
            return
        token = make_token(job_id, self.secret)
        db.create_approval(self.conn, job_id, token)
        if self._auto_ok(job_id, score):
            db.record_decision(self.conn, job_id, "APPLY")
            self._move(job_id, Status.AWAITING_APPROVAL, "Orchestrator", f"auto-approved: score {score['total']:.0f}")
            self._move(job_id, Status.APPROVED, "Orchestrator", "auto-approved, no reply needed")
            return
        args = [self._job(job_id), score, db.get_resume(self.conn, job_id), db.get_parsed(self.conn, job_id), token]
        async for ev in self._invoke(ctx, "notifier", args, []):
            yield ev
        self._move(job_id, Status.AWAITING_APPROVAL, "Notifier", "approval email sent")

    async def _step_approved(self, ctx, job_id):
        approval = db.get_approval(self.conn, job_id)
        if not approval or approval["decision"] != "APPLY":
            raise Guardrail(f"{job_id}: refusing to apply without a recorded APPLY decision")
        existing = db.get_application(self.conn, job_id)
        if existing and not existing["dry_run"] and existing["outcome"] == "APPLIED":
            self._move(job_id, Status.APPLIED, "Applier", "already applied earlier, not re-submitting")
            return
        out: list = []
        args = [self._job(job_id), db.get_resume(self.conn, job_id), self.dry_run]
        async for ev in self._invoke(ctx, "applier", args, out):
            yield ev
        result = out[0]
        outcome = result["outcome"]
        db.record_application(self.conn, job_id, outcome, self.dry_run, result.get("ats", ""), result.get("note", ""))
        if outcome == "APPLIED" and not self.dry_run:
            self._move(job_id, Status.APPLIED, "Applier", result.get("note", "submitted"))
        else:  # NEEDS_MANUAL, DRY_RUN, or anything unexpected: hand over to the user
            self._move(job_id, Status.NEEDS_MANUAL, "Applier", result.get("note", outcome))

    # ---- entry point 2: approval poll (every 15 min) -------------------
    async def _replies(self, ctx):
        out: list = []
        async for ev in self._invoke(ctx, "reply_poller", [], out):
            yield ev
        for reply in out[0] or []:
            job_id = reply["job_id"]
            job = db.get_job(self.conn, job_id)
            if job is None or Status(job["status"]) != Status.AWAITING_APPROVAL:
                self._emit(job_id, "Notifier", "ignored: job not awaiting approval")
                continue
            if not verify(job_id, reply.get("token", ""), self.secret):
                self._emit(job_id, "Notifier", "ignored: invalid token")
                continue
            db.record_decision(self.conn, job_id, reply["decision"])
            if reply["decision"] == "APPLY":
                self._move(job_id, Status.APPROVED, "Notifier", "you replied APPLY")
                async for ev in self._advance(ctx, job_id):
                    yield ev
            else:
                self._move(job_id, Status.CLOSED, "Notifier", "you replied SKIP")

    def close_stale(self, now: dt.datetime | None = None) -> list[str]:
        now = now or dt.datetime.now(dt.timezone.utc)
        limit = dt.timedelta(hours=self.profile["approval"]["timeout_hours"])
        closed = []
        for job in db.jobs_with_status(self.conn, Status.AWAITING_APPROVAL):
            approval = db.get_approval(self.conn, job["id"])
            asked = dt.datetime.fromisoformat(approval["requested_at"])
            if now - asked > limit:
                self._move(job["id"], Status.CLOSED, "Orchestrator", "no reply within timeout")
                closed.append(job["id"])
        return closed

    # ---- entry point 3: inbox monitor (hourly) -------------------------
    async def _inbox(self, ctx):
        applied = db.jobs_with_status(self.conn, Status.APPLIED)
        if not applied or "inbox_monitor" not in self.agents:
            return
        out: list = []
        async for ev in self._invoke(ctx, "inbox_monitor", [applied], out):
            yield ev
        for ev in out[0] or []:
            if not db.record_mail_event(self.conn, ev["job_id"], ev["gmail_id"], ev["label"], ev.get("summary", "")):
                continue  # already processed this email
            self._move(ev["job_id"], Status.RESPONDED, "Inbox Monitor", ev["label"])
            if ev["label"] in ("interview", "assessment"):
                self._alerts.append(ev)
                if "alerter" in self.agents:
                    try:
                        async for e2 in self._invoke(ctx, "alerter", [self._job(ev["job_id"]), ev], []):
                            yield e2
                    except Exception as e:  # noqa: BLE001 - a failed alert must not undo the status change
                        log.warning("alert email failed: %s", e)
