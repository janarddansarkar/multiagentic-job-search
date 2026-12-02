"""Model helpers for ADK LlmAgents. Production passes a Gemini model name; tests and offline runs pass CallableLlm."""
import json
import os
from typing import Any

from google.adk.models import BaseLlm
from google.adk.models.llm_response import LlmResponse
from google.genai import types


def default_model() -> str:
    return os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")


class CallableLlm(BaseLlm):
    """An ADK model backed by a Python function fn(system, prompt) -> dict|str. For tests and offline demos."""

    model: str = "callable"
    fn: Any = None

    async def generate_content_async(self, llm_request, stream: bool = False):
        system = llm_request.config.system_instruction if llm_request.config else ""
        if not isinstance(system, str):
            system = " ".join(p.text or "" for p in getattr(system, "parts", []) or [])
        prompt = "\n".join(p.text or "" for c in llm_request.contents for p in (c.parts or []))
        out = self.fn(system, prompt)
        text = out if isinstance(out, str) else json.dumps(out)
        yield LlmResponse(content=types.Content(role="model", parts=[types.Part(text=text)]))
