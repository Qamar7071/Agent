"""Structured JSON from the model, validated with pydantic, retried once on invalid output.

Uses Raahi's existing OpenAI-compatible client (agent/llm.py: provider fallback, deadline,
key redaction). The model's reply must be one JSON object; if it isn't, or it fails the
schema, the error is sent back once and the model gets a second try.
"""
from __future__ import annotations

import json
import logging
import re
import time
from typing import TypeVar

from pydantic import BaseModel, ValidationError

import config

log = logging.getLogger("raahi.group.llm")
T = TypeVar("T", bound=BaseModel)


class JSONOutputError(RuntimeError):
    """The model did not return valid JSON for the schema (after the retry)."""


def extract_json(text: str) -> dict:
    """Pull one JSON object out of a reply (tolerates ```json fences and text around it)."""
    t = (text or "").strip()
    fence = re.search(r"```(?:json)?\s*(\{.*\})\s*```", t, re.S)
    if fence:
        t = fence.group(1)
    start, end = t.find("{"), t.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("no JSON object in the reply")
    return json.loads(t[start:end + 1])


def ask(system: str, user: str, schema: type[T], *, deadline: float, retries: int = 1,
        on_call=None) -> tuple[T, dict]:
    """Ask the model for JSON matching `schema`. Returns (object, meta).

    meta = {"model", "provider", "attempts", "ms"}. Raises JSONOutputError or llm.LLMUnavailable.
    `on_call(name, ok, ms, detail)` is told about every model call (for the trace).
    """
    from agent import llm
    if not config.llm_enabled():
        raise llm.LLMUnavailable("No AI provider is configured.")
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    last_error = ""
    for attempt in range(retries + 1):
        started = time.monotonic()
        resp = llm.complete(messages, None, deadline)
        text = resp["message"].get("content") or ""
        ms = int((time.monotonic() - started) * 1000)
        try:
            obj = schema.model_validate(extract_json(text))
            if on_call:
                on_call(f"llm.json({resp['model']})", True, ms, f"attempt {attempt + 1}")
            return obj, {"model": resp["model"], "provider": resp["provider"], "attempts": attempt + 1, "ms": ms}
        except (ValueError, ValidationError) as exc:
            if isinstance(exc, ValidationError):
                last_error = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors())[:600]
            else:
                last_error = str(exc)[:300]
            log.warning("invalid JSON from model (attempt %s): %s", attempt + 1, last_error)
            if on_call:
                on_call(f"llm.json({resp['model']})", False, ms, f"invalid JSON: {last_error[:160]}")
            messages += [{"role": "assistant", "content": text[:4000]},
                         {"role": "user", "content": "Your reply was not valid for the required JSON schema: "
                          f"{last_error}. Reply again with ONLY the corrected JSON object."}]
    raise JSONOutputError(last_error or "invalid JSON")
