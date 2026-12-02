"""ADK building blocks shared by every agent.

CodeAgent is an ADK BaseAgent that runs one method of a plain Python implementation in a worker thread
(HTTP, Gmail and sync Playwright all block). Inputs and outputs travel through session state:
    <agent name>_input   a list of positional arguments, set by the orchestrator
    <agent name>_output  the method's JSON-serializable result
"""
import asyncio
from typing import Any, AsyncGenerator

from google.adk.agents import BaseAgent
from google.adk.agents.invocation_context import InvocationContext
from google.adk.events import Event, EventActions
from google.genai import types
from pydantic import ConfigDict


def text_event(author: str, text: str, delta: dict | None = None) -> Event:
    return Event(author=author, content=types.Content(role="model", parts=[types.Part(text=text)]),
                 actions=EventActions(state_delta=delta or {}))


def state_event(author: str, delta: dict) -> Event:
    return Event(author=author, actions=EventActions(state_delta=delta))


class CodeAgent(BaseAgent):
    model_config = ConfigDict(arbitrary_types_allowed=True)
    impl: Any = None
    method: str = ""

    async def _run_async_impl(self, ctx: InvocationContext) -> AsyncGenerator[Event, None]:
        args = ctx.session.state.get(f"{self.name}_input") or []
        result = await asyncio.to_thread(getattr(self.impl, self.method), *args)
        yield text_event(self.name, f"{self.name}.{self.method} done", {f"{self.name}_output": result})
