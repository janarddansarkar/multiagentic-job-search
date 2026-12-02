"""Resume Tailor as a proper ADK agent: a custom BaseAgent that runs an inner LlmAgent (structured output) in a
validate-and-retry loop. Everything the LLM returns is checked by ResumeTailor.validate before it reaches the resume."""
import asyncio
from typing import Any, AsyncGenerator

from google.adk.agents import BaseAgent, LlmAgent
from google.adk.agents.invocation_context import InvocationContext
from google.adk.events import Event
from pydantic import BaseModel, ConfigDict

from ..base import state_event, text_event
from .tailor import SYSTEM, ResumeTailor


class Claim(BaseModel):
    text: str
    fact_ids: list[str]


class BlockAnswer(BaseModel):
    id: str
    items: list[Claim]


class TailorAnswer(BaseModel):
    blocks: list[BlockAnswer]


class ResumeTailorAgent(BaseAgent):
    """Input [job, parsed] -> {base, pdf_path, diff_path, pages, claims, dropped}."""

    model_config = ConfigDict(arbitrary_types_allowed=True)
    tailorer: Any = None

    def __init__(self, tailorer: ResumeTailor, model, **kw):
        llm = LlmAgent(name="tailor_llm", model=model, include_contents="none", output_schema=TailorAnswer,
                       output_key="tailor_answer", instruction=lambda c: SYSTEM + "\n\n" + c.state["tailor_prompt"],
                       description="Rewrites marked resume blocks using only fact-bank facts.")
        super().__init__(name="resume_tailor", description="Tailors the master LaTeX resume to one job.",
                         sub_agents=[llm], tailorer=tailorer, **kw)

    async def _run_async_impl(self, ctx: InvocationContext) -> AsyncGenerator[Event, None]:
        job, parsed = ctx.session.state[f"{self.name}_input"]
        t = self.tailorer
        base, master_path, master, blocks = t.load(job)
        feedback = ""
        for attempt in range(1, t.max_attempts + 1):
            last = attempt == t.max_attempts
            yield state_event(self.name, {"tailor_prompt": t.build_prompt(job, parsed, blocks, feedback),
                                          "tailor_answer": None})
            async for ev in self.sub_agents[0].run_async(ctx):
                yield ev
            good, problems = t.validate(ctx.session.state.get("tailor_answer"), blocks)
            if problems and not last:
                feedback = "\n".join(problems)
                continue
            result, retry_feedback = await asyncio.to_thread(t.render, job, base, master_path, master, good, problems, last)
            if result:
                yield text_event(self.name, f"tailored resume ({len(result['claims'])} claims)",
                                 {f"{self.name}_output": result})
                return
            feedback = retry_feedback
        raise RuntimeError("tailor produced no result")
