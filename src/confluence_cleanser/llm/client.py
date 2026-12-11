"""LLM client for the LiteLLM proxy (OpenAI-compatible) in front of vLLM + Gemma 4.

* Structured output via response_format=json_schema (vLLM guided decoding); every reply is also
  validated with Pydantic, with one corrective retry.
* Every attempt is written to the local ledger (tool, page, latency, tokens, outcome), and tagged
  with LiteLLM `metadata` so LiteLLM's own logs can be joined to ours if you enable them.
"""
from __future__ import annotations

import base64
import json
import re
import time
from dataclasses import dataclass
from typing import Protocol, TypeVar

import requests
from pydantic import BaseModel, ValidationError

from ..config import LLMSettings
from ..metrics.ledger import Ledger

T = TypeVar("T", bound=BaseModel)


class LLMError(RuntimeError):
    pass


@dataclass
class CallContext:
    run_id: str | None
    page_id: str | None
    tool: str


class JSONLLM(Protocol):
    model_name: str

    def complete_json(self, *, purpose: str, system: str, user: str, schema: type[T], ctx: CallContext,
                      images: list[tuple[bytes, str]] | None = None) -> T: ...


def _strip_fences(s: str) -> str:
    s = s.strip()
    m = re.match(r"^```(?:json)?\s*(.*?)\s*```$", s, re.S)
    return m.group(1) if m else s


def estimate_tokens(text: str) -> int:
    return int(len(text) / 3.5) + 1


class LiteLLMClient:
    def __init__(self, cfg: LLMSettings, api_key: str, ledger: Ledger | None):
        self.cfg = cfg
        self.model_name = cfg.model
        self.ledger = ledger
        self.s = requests.Session()
        if api_key:
            self.s.headers["Authorization"] = f"Bearer {api_key}"
        self.url = cfg.base_url.rstrip("/") + "/chat/completions"

    def _post(self, body: dict) -> tuple[dict | None, int | None, str | None]:
        last_err = None
        for attempt in range(self.cfg.http_retries + 1):
            try:
                r = self.s.post(self.url, json=body, timeout=self.cfg.timeout_s)
            except requests.RequestException as exc:
                last_err = f"connection: {exc}"
                time.sleep(min(30, 2 ** attempt))
                continue
            if r.status_code in (429, 500, 502, 503, 504):
                last_err = f"http {r.status_code}: {r.text[:200]}"
                time.sleep(min(30, 2 ** attempt))
                continue
            if r.status_code != 200:
                return None, r.status_code, f"http {r.status_code}: {r.text[:300]}"
            return r.json(), 200, None
        return None, None, last_err

    def complete_json(self, *, purpose: str, system: str, user: str, schema: type[T], ctx: CallContext,
                      images: list[tuple[bytes, str]] | None = None) -> T:
        model = (self.cfg.vision_model or self.cfg.model) if images else self.cfg.model
        if images:
            content: list[dict] | str = [{"type": "text", "text": user}] + [
                {"type": "image_url", "image_url": {"url": f"data:{mt};base64,{base64.b64encode(data).decode()}"}}
                for data, mt in images
            ]
        else:
            content = user
        messages: list[dict] = [{"role": "system", "content": system}, {"role": "user", "content": content}]
        if self.cfg.use_json_schema:
            rf = {"type": "json_schema", "json_schema": {"name": schema.__name__, "schema": schema.model_json_schema(), "strict": True}}
        else:
            rf = {"type": "json_object"}
            messages[0]["content"] += "\n\nReply with JSON only, matching this schema:\n" + json.dumps(schema.model_json_schema())

        last_error = ""
        for attempt in range(1, self.cfg.schema_retries + 2):
            body = {
                "model": model,
                "messages": messages,
                "temperature": self.cfg.temperature,
                "max_tokens": self.cfg.max_output_tokens,
                "response_format": rf,
                "metadata": {"tool": ctx.tool, "purpose": purpose, "run_id": ctx.run_id, "page_id": ctx.page_id},
                "user": f"confluence-cleanser:{ctx.tool}",
                **self.cfg.extra_body,
            }
            t0 = time.monotonic()
            data, http_status, err = self._post(body)
            latency = int((time.monotonic() - t0) * 1000)
            usage = (data or {}).get("usage") or {}
            record = dict(run_id=ctx.run_id, page_id=ctx.page_id, tool=ctx.tool, purpose=purpose, model=model,
                          attempt=attempt, http_status=http_status, latency_ms=latency,
                          prompt_tokens=usage.get("prompt_tokens"), completion_tokens=usage.get("completion_tokens"))
            if data is None:
                if self.ledger:
                    self.ledger.llm_call(**record, status="error", schema_valid=0, error=err)
                raise LLMError(err or "LLM call failed")
            text = ((data.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
            try:
                obj = schema.model_validate(json.loads(_strip_fences(text)))
                if self.ledger:
                    self.ledger.llm_call(**record, status="success", schema_valid=1)
                return obj
            except (json.JSONDecodeError, ValidationError) as exc:
                last_error = str(exc)[:500]
                if self.ledger:
                    self.ledger.llm_call(**record, status="invalid_output", schema_valid=0, error=last_error)
                messages = messages + [
                    {"role": "assistant", "content": text[:4000]},
                    {"role": "user", "content": f"That reply was not valid JSON for the schema ({last_error[:300]}). Reply again with only the corrected JSON."},
                ]
        raise LLMError(f"invalid structured output after retries: {last_error}")
