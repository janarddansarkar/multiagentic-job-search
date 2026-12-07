"""Model helpers for ADK LlmAgents. Production passes a Gemini model name; tests and offline runs pass CallableLlm."""
import json
import os
from typing import Any

from google.adk.models import BaseLlm
from google.adk.models.llm_response import LlmResponse
from google.genai import types


def ollama_host() -> str:
    return os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/")


def provider() -> str:
    return "ollama" if os.environ.get("LLM_PROVIDER", "gemini").strip().lower() == "ollama" else "gemini"


def llm_ready() -> bool:
    """True when the configured provider can be used: a Gemini key, or an Ollama model name."""
    if provider() == "ollama":
        return bool(os.environ.get("OLLAMA_MODEL", "").strip())
    return bool(os.environ.get("GOOGLE_API_KEY"))


def default_model():
    """A Gemini model name (str) or an OllamaLlm instance, chosen by LLM_PROVIDER."""
    if provider() == "ollama":
        return OllamaLlm(model=os.environ.get("OLLAMA_MODEL", "").strip())
    return os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")


def _schema_of(cfg) -> dict | None:
    for attr in ("response_json_schema", "response_schema"):
        sc = getattr(cfg, attr, None)
        if sc is None:
            continue
        if isinstance(sc, dict):
            return sc
        if hasattr(sc, "model_json_schema"):
            return sc.model_json_schema()
    return None


class OllamaLlm(BaseLlm):
    """An ADK model that talks to a local Ollama server (/api/chat). No extra dependency; JSON output is
    constrained to the agent's output_schema when it has one."""

    model: str = ""

    async def generate_content_async(self, llm_request, stream: bool = False):
        import asyncio

        cfg = llm_request.config
        system = cfg.system_instruction if cfg else ""
        if not isinstance(system, str):
            system = " ".join(p.text or "" for p in getattr(system, "parts", []) or [])
        prompt = "\n".join(p.text or "" for c in llm_request.contents for p in (c.parts or []))
        schema = _schema_of(cfg) if cfg else None
        body = {"model": self.model, "stream": False, "think": False,
                "messages": ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": prompt}],
                "options": {"temperature": 0.2}}
        if schema is not None:
            body["format"] = schema
        elif cfg is not None and getattr(cfg, "response_mime_type", None) == "application/json":
            body["format"] = "json"

        def call() -> str:
            import urllib.request

            req = urllib.request.Request(ollama_host() + "/api/chat", json.dumps(body).encode(),
                                         {"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=600) as r:
                return json.load(r)["message"]["content"]

        try:
            text = await asyncio.to_thread(call)
        except Exception as e:
            raise RuntimeError(f"Ollama call failed ({ollama_host()}, model {self.model!r}): {e}. "
                               f"Is `ollama serve` running and the model pulled?") from e
        yield LlmResponse(content=types.Content(role="model", parts=[types.Part(text=text)]))


def list_ollama_models() -> list[str]:
    import urllib.request

    try:
        with urllib.request.urlopen(ollama_host() + "/api/tags", timeout=2) as r:
            names = [m["name"] for m in json.load(r).get("models", [])]
    except Exception:
        return []
    return sorted(n for n in names if "embed" not in n and "minilm" not in n and not n.startswith("bge"))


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
