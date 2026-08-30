"""Provider-agnostic chat interface with tool calling."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass
class ToolCall:
    name: str
    arguments: dict[str, Any]
    call_id: str = ""


@dataclass
class LLMResponse:
    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    raw: dict = field(default_factory=dict)

    @property
    def wants_tools(self) -> bool:
        return bool(self.tool_calls)


class LLMError(RuntimeError):
    """Any failure talking to the model provider."""


class LLMProvider(Protocol):
    name: str

    def chat(self, system: str, messages: list[dict],
             tools: list[dict]) -> LLMResponse:
        """
        messages: [{"role": "user"|"assistant"|"tool", "content": str,
                    "tool_calls": [...], "tool_call_id": str, "name": str}]
        tools: JSON-schema tool definitions in the neutral format from tools.py
        """
        ...
