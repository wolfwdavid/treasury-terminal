"""LLM providers behind one call: complete_json(system, messages, schema) -> dict.
LLM_PROVIDER = ollama (default) | gemini | anthropic | none. Plain REST via httpx; no vendor SDKs.
LLM_MODE = hybrid (default: rule planner runs the tools, one LLM call explains) | agentic (LLM drives the loop)."""
from __future__ import annotations

import json
import os

import httpx
from dotenv import load_dotenv

load_dotenv()

DEFAULT_MODELS = {"ollama": "gemma4:e4b", "gemini": "gemini-flash-latest", "anthropic": "claude-opus-5-5", "none": "rules"}

STEP_SCHEMA = {
    "type": "object",
    "properties": {
        "thought": {"type": "string"},
        "tool": {"type": ["string", "null"]},
        "args_json": {"type": "string"},
        "answer": {"type": ["string", "null"]},
    },
    "required": ["thought", "tool", "args_json", "answer"],
    "additionalProperties": False,
}


def provider() -> str:
    return os.getenv("LLM_PROVIDER", "ollama").strip().lower()


def model() -> str:
    return os.getenv("LLM_MODEL") or DEFAULT_MODELS.get(provider(), "")


def mode() -> str:
    if provider() == "none":
        return "rules"
    m = os.getenv("LLM_MODE", "hybrid").strip().lower()
    return m if m in ("agentic", "hybrid") else "hybrid"


KEEP_ALIVE = os.getenv("OLLAMA_KEEP_ALIVE", "30m")


def ollama_url() -> str:
    return os.getenv("OLLAMA_URL", "http://localhost:11434").rstrip("/")


def ollama_reachable() -> bool:
    try:
        return httpx.get(ollama_url() + "/api/tags", timeout=1.0).status_code == 200
    except httpx.HTTPError:
        return False


def warm() -> None:
    """Load the Ollama model into memory (empty prompt = load only) so the first demo call is not cold."""
    try:
        httpx.post(ollama_url() + "/api/generate", timeout=180, json={"model": model(), "prompt": "", "keep_alive": KEEP_ALIVE})
    except httpx.HTTPError:
        pass


def _ollama(system, messages, schema) -> str:
    r = httpx.post(ollama_url() + "/api/chat", timeout=120, json={
        "model": model(), "messages": [{"role": "system", "content": system}, *messages], "stream": False,
        "think": False, "format": schema, "options": {"temperature": 0.2}, "keep_alive": KEEP_ALIVE})
    r.raise_for_status()
    return r.json()["message"]["content"]


def _gemini(system, messages, schema) -> str:
    key = os.environ["GEMINI_API_KEY"]
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model()}:generateContent"
    body = {"systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "model" if m["role"] == "assistant" else "user", "parts": [{"text": m["content"]}]}
                         for m in messages],
            "generationConfig": {"responseMimeType": "application/json", "responseJsonSchema": schema, "temperature": 0.2}}
    r = httpx.post(url, json=body, headers={"x-goog-api-key": key}, timeout=60)
    r.raise_for_status()
    return r.json()["candidates"][0]["content"]["parts"][0]["text"]


def _anthropic(system, messages, schema) -> str:
    r = httpx.post("https://api.anthropic.com/v1/messages", timeout=120,
                   headers={"x-api-key": os.environ["ANTHROPIC_API_KEY"], "anthropic-version": "2023-06-01"},
                   json={"model": model(), "max_tokens": 4000, "system": system, "messages": messages,
                         "output_config": {"format": {"type": "json_schema", "schema": schema}, "effort": "low"}})
    r.raise_for_status()
    data = r.json()
    if data.get("stop_reason") == "refusal":
        raise RuntimeError("model refused")
    return next(b["text"] for b in data["content"] if b["type"] == "text")


_CALLS = {"ollama": _ollama, "gemini": _gemini, "anthropic": _anthropic}


def complete_json(system: str, messages: list[dict], schema: dict = STEP_SCHEMA) -> dict:
    """messages: [{role: user|assistant, content: str}]. Raises on transport errors or unparseable JSON."""
    fn = _CALLS.get(provider())
    if fn is None:
        raise RuntimeError(f"no LLM for provider {provider()!r}")
    out = json.loads(fn(system, messages, schema))
    if not isinstance(out, dict):
        raise ValueError("LLM returned non-object JSON")
    return out
