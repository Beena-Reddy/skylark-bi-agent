"""
Groq provider. OpenAI-compatible chat completions, so the tool schema passes
through almost unchanged. Kept as a drop-in alternative to Gemini.
"""
from __future__ import annotations

import json
import logging
import time

import httpx

from .base import LLMError, LLMResponse, ToolCall

log = logging.getLogger(__name__)

URL = "https://api.groq.com/openai/v1/chat/completions"


class GroqProvider:
    name = "groq"

    def __init__(self, api_key: str, model: str, timeout: int = 45):
        self.api_key = api_key
        self.model = model
        self._client = httpx.Client(
            timeout=timeout,
            headers={"Authorization": f"Bearer {api_key}",
                     "Content-Type": "application/json"})

    def chat(self, system: str, messages: list[dict],
             tools: list[dict]) -> LLMResponse:
        msgs: list[dict] = [{"role": "system", "content": system}]
        for m in messages:
            if m["role"] == "user":
                msgs.append({"role": "user", "content": m["content"]})
            elif m["role"] == "assistant":
                entry: dict = {"role": "assistant",
                               "content": m.get("content") or None}
                if m.get("tool_calls"):
                    entry["tool_calls"] = [
                        {"id": tc.get("call_id") or f"call_{i}",
                         "type": "function",
                         "function": {"name": tc["name"],
                                      "arguments": json.dumps(tc["arguments"])}}
                        for i, tc in enumerate(m["tool_calls"])
                    ]
                msgs.append(entry)
            elif m["role"] == "tool":
                msgs.append({"role": "tool",
                             "tool_call_id": m.get("tool_call_id", "call_0"),
                             "name": m["name"],
                             "content": m["content"]})

        payload = {"model": self.model, "messages": msgs, "temperature": 0.2,
                   "max_tokens": 2048}
        if tools:
            payload["tools"] = [{"type": "function",
                                 "function": {"name": t["name"],
                                              "description": t["description"],
                                              "parameters": t["parameters"]}}
                                for t in tools]
            payload["tool_choice"] = "auto"

        last_error = ""
        for attempt in range(4):
            try:
                resp = self._client.post(URL, json=payload)
            except httpx.RequestError as exc:
                last_error = str(exc)
                time.sleep(2 ** attempt)
                continue

            if resp.status_code == 429:
                wait = float(resp.headers.get("retry-after", 2 ** attempt + 2))
                time.sleep(min(wait, 20))
                last_error = "rate limited"
                continue
            if resp.status_code in (500, 502, 503, 504):
                time.sleep(2 ** attempt)
                last_error = f"HTTP {resp.status_code}"
                continue
            if resp.status_code == 401:
                raise LLMError("Groq rejected the API key. Create a new one at "
                               "https://console.groq.com and update your secrets.")
            if resp.status_code >= 400:
                raise LLMError(f"Groq returned HTTP {resp.status_code}: "
                               f"{resp.text[:300]}")

            data = resp.json()
            choice = (data.get("choices") or [{}])[0]
            msg = choice.get("message", {})
            calls = []
            for i, tc in enumerate(msg.get("tool_calls") or []):
                fn = tc.get("function", {})
                try:
                    args = json.loads(fn.get("arguments") or "{}")
                except json.JSONDecodeError:
                    args = {}
                calls.append(ToolCall(name=fn.get("name", ""), arguments=args,
                                      call_id=tc.get("id", f"call_{i}")))
            return LLMResponse(text=(msg.get("content") or "").strip(),
                               tool_calls=calls, raw=data)

        raise LLMError(f"Could not get a response from Groq after several "
                       f"attempts ({last_error}).")
