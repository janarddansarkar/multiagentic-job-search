"""Match Scorer as an ADK agent: an inner LlmAgent judges role fit (structured output); everything else is code."""
from typing import Any, AsyncGenerator

from google.adk.agents import BaseAgent, LlmAgent
from google.adk.agents.invocation_context import InvocationContext
from google.adk.events import Event
from pydantic import BaseModel, ConfigDict, Field

from ..base import state_event, text_event
from .scorer import SYSTEM, MatchScorer


class RoleFit(BaseModel):
    score: float = Field(description="0-100 fit of role, level and domain")
    reason: str = Field(description="one sentence")


class MatchScorerAgent(BaseAgent):
    """Input [job, parsed, resume] -> {total, breakdown, reasons}."""

    model_config = ConfigDict(arbitrary_types_allowed=True)
    scorer: Any = None

    def __init__(self, scorer: MatchScorer, model, **kw):
        llm = LlmAgent(name="role_fit_llm", model=model, include_contents="none", output_schema=RoleFit,
                       output_key="role_fit", instruction=lambda c: SYSTEM + "\n\n" + c.state["role_fit_prompt"],
                       description="Judges role fit from the candidate facts only.")
        super().__init__(name="match_scorer", description="Weighted job-to-candidate match score.",
                         sub_agents=[llm], scorer=scorer, **kw)

    async def _run_async_impl(self, ctx: InvocationContext) -> AsyncGenerator[Event, None]:
        job, parsed, resume = ctx.session.state[f"{self.name}_input"]
        yield state_event(self.name, {"role_fit_prompt": self.scorer.role_prompt(job, parsed), "role_fit": None})
        async for ev in self.sub_agents[0].run_async(ctx):
            yield ev
        result = self.scorer.score_with(job, parsed, resume, ctx.session.state["role_fit"])
        yield text_event(self.name, f"score {result['total']}", {f"{self.name}_output": result})
