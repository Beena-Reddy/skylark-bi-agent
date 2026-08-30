"""
Google Gemini provider (AI Studio free tier).

Talks to the REST endpoint directly rather than through the SDK: two fewer
dependencies, and the request shape is stable enough that pinning to it is
lower risk than tracking SDK releases.
"""
from __future__ import annotations

import json
import logging
import time

import httpx

from .base import LLMError, LLMResponse, ToolCall

log = logging.getLogger(__name__)

BASE = "https://generativelanguage.googleapis.com/v1beta/models"


def _to_gemini_schema(tool: dict) -> dict:
    """Neutral tool schema -> Gemini functionDeclaration."""
    return {
        "name": tool["name"],
        "description": tool["description"],
        "parameters": tool.get("parameters") or {"type": "object", "properties": {}},
    }


class GeminiProvider:
    name = "gemini"

    def __init__(self, api_key: str, model: str, timeout: int = 45):
        self.api_key = api_key
        self.model = model
        self._client = httpx.Client(timeout=timeout)

    def _contents(self, messages: list[dict]) -> list[dict]:
        contents = []
        for m in messages:
            role = m["role"]
            if role == "user":
                contents.append({"role": "user",
                                 "parts": [{"text": m["content"]}]})
            elif role == "assistant":
                parts = []
                if m.get("content"):
                    parts.append({"text": m["content"]})
                for tc in m.get("tool_calls", []):
                    parts.append({"functionCall": {"name": tc["name"],
                                                   "args": tc["arguments"]}})
                if parts:
                    contents.append({"role": "model", "parts": parts})
            elif role == "tool":
                contents.append({
                    "role": "user",
                    "parts": [{"functionResponse": {
                        "name": m["name"],
                        "response": {"result": m["content"]},
                    }}],
                })
        return contents

    def chat(self, system: str, messages: list[dict],
             tools: list[dict]) -> LLMResponse:
        payload = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": self._contents(messages),
            "generationConfig": {"temperature": 0.2, "maxOutputTokens": 2048},
        }
        if tools:
            payload["tools"] = [{"functionDeclarations":
                                 [_to_gemini_schema(t) for t in tools]}]

        url = f"{BASE}/{self.model}:generateContent"
        last_error = ""
        for attempt in range(4):
            try:
                resp = self._client.post(
                    url, params={"key": self.api_key}, json=payload)
            except httpx.RequestError as exc:
                last_error = str(exc)
                time.sleep(2 ** attempt)
                continue

            if resp.status_code == 429:
                # Free tier throttles per minute. Waiting is the correct move.
                wait = min(2 ** attempt + 2, 20)
                log.warning("Gemini rate limit, sleeping %ss", wait)
                time.sleep(wait)
                last_error = "rate limited"
                continue
            if resp.status_code in (500, 502, 503, 504):
                time.sleep(2 ** attempt)
                last_error = f"HTTP {resp.status_code}"
                continue
            if resp.status_code == 400 and "API_KEY_INVALID" in resp.text:
                raise LLMError(
                    "Google rejected the API key. Create a new one at "
                    "https://aistudio.google.com and update your secrets.")
            if resp.status_code >= 400:
                raise LLMError(f"Gemini returned HTTP {resp.status_code}: "
                               f"{resp.text[:300]}")

            data = resp.json()
            candidates = data.get("candidates") or []
            if not candidates:
                fb = data.get("promptFeedback", {})
                raise LLMError(f"Gemini returned no answer. {fb}")

            parts = candidates[0].get("content", {}).get("parts", [])
            text_bits, calls = [], []
            for i, part in enumerate(parts):
                if "text" in part:
                    text_bits.append(part["text"])
                if "functionCall" in part:
                    fc = part["functionCall"]
                    calls.append(ToolCall(name=fc.get("name", ""),
                                          arguments=fc.get("args") or {},
                                          call_id=f"call_{i}"))
            return LLMResponse(text="".join(text_bits).strip(),
                               tool_calls=calls, raw=data)

        raise LLMError(
            f"Could not get a response from Gemini after several attempts "
            f"({last_error}). The free tier limits requests per minute -- "
            f"waiting a moment usually clears it.")
