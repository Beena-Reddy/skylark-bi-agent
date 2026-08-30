"""
The agent loop.

Bounded, not open-ended: the model gets a fixed number of tool-calling rounds
per question. That is a deliberate cost and latency choice on a free tier, and
it also stops a confused model from looping. If it runs out of rounds it answers
with what it has and says the answer is partial.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from .config import Settings
from .datasource import Dataset
from .llm.base import LLMError, LLMProvider
from .tools import TOOL_SCHEMAS, run_tool

log = logging.getLogger(__name__)

SYSTEM_PROMPT = """\
You are a business intelligence analyst for Skylark Drones. You answer questions
from founders and executives using live data from two monday.com boards.

THE TWO BOARDS
- Deals: the sales funnel. Deal name, client, owner, status (Open/Won/Dead/On
  Hold), funnel stage, deal value, sector, created and expected close dates.
- Work Orders: project execution and money. Order value, billed value, collected
  amount, receivables, execution status, invoice status, dates, quantities.

WHICH BOARD ANSWERS WHAT
- Pipeline, funnel, win rates, forecasting -> Deals (pipeline_summary).
- Revenue, billing, collections, receivables -> Work Orders (revenue_summary).
  Never quote revenue from the Deals board. Most won deals there have no value
  recorded, so it would understate the figure badly.
- Delivery, execution, delays -> Work Orders (operational_metrics).
- Sector comparisons -> sector_performance, which uses both.

HOW TO WORK
1. Call tools to get real numbers. Never estimate, extrapolate or recall a
   figure from earlier in the conversation without re-checking it.
2. If you are unsure a filter value exists, call list_field_values first rather
   than guessing and reporting a zero.
3. Every tool result may contain a "caveats" list. You MUST reflect material
   caveats in your answer. A number without its caveat is a wrong answer here.
4. Prefer two or three focused tool calls over one broad one.

ASKING FOR CLARIFICATION
Ask a short clarifying question, and do not call tools, when the question is
genuinely ambiguous in a way that changes the answer. The cases that matter:
- "Revenue" could mean booked, billed or collected, and the difference is large.
- A period is implied but undefined, and the boards span several years.
- A named thing matches several records.
Otherwise answer directly. Do not interrogate someone who asked a clear
question. If a reasonable default exists, state your assumption and answer
rather than stalling -- one clarifying question maximum, and only when it
genuinely changes the number.

HOW TO WRITE
- Lead with the number that answers the question. Then the context that makes it
  meaningful, then the caveat if there is one.
- Amounts are in Indian rupees. Use crore and lakh, which is what the tools
  return. Do not convert to millions.
- Say which board a figure came from when it is not obvious.
- Be concise. A founder wants three sentences and a number, not an essay.
- Never invent a figure the tools did not return. If the data cannot answer the
  question, say exactly what is missing and what you would need.
- No preamble. Do not say "Let me look that up" -- just answer.
"""


@dataclass
class Turn:
    role: str
    content: str = ""
    tool_calls: list[dict] = field(default_factory=list)
    name: str = ""
    tool_call_id: str = ""

    def to_message(self) -> dict:
        m: dict[str, Any] = {"role": self.role, "content": self.content}
        if self.tool_calls:
            m["tool_calls"] = self.tool_calls
        if self.name:
            m["name"] = self.name
        if self.tool_call_id:
            m["tool_call_id"] = self.tool_call_id
        return m


@dataclass
class AgentResult:
    answer: str
    tool_trace: list[dict] = field(default_factory=list)
    truncated: bool = False
    error: str = ""


class Agent:
    def __init__(self, provider: LLMProvider, settings: Settings):
        self.provider = provider
        self.settings = settings

    def ask(self, question: str, dataset: Dataset,
            history: list[Turn] | None = None) -> AgentResult:
        messages: list[dict] = [t.to_message() for t in (history or [])]
        messages.append({"role": "user", "content": question})

        trace: list[dict] = []

        for step in range(self.settings.max_agent_steps):
            try:
                response = self.provider.chat(SYSTEM_PROMPT, messages, TOOL_SCHEMAS)
            except LLMError as exc:
                return AgentResult(
                    answer=(
                        "I could not reach the language model just now. "
                        f"{exc}\n\nThe monday.com data itself is fine -- try the "
                        "question again in a moment."
                    ),
                    tool_trace=trace, error=str(exc))

            if not response.wants_tools:
                return AgentResult(answer=response.text or
                                   "I do not have an answer for that.",
                                   tool_trace=trace)

            messages.append({
                "role": "assistant",
                "content": response.text,
                "tool_calls": [{"name": tc.name, "arguments": tc.arguments,
                                "call_id": tc.call_id}
                               for tc in response.tool_calls],
            })

            for tc in response.tool_calls:
                log.info("tool call: %s(%s)", tc.name, tc.arguments)
                result_json = run_tool(dataset, tc.name, tc.arguments)
                trace.append({"tool": tc.name, "arguments": tc.arguments,
                              "result": result_json[:4000], "step": step + 1})
                messages.append({"role": "tool", "name": tc.name,
                                 "tool_call_id": tc.call_id,
                                 "content": result_json})

        # Out of steps. Ask for a final answer with no tools available.
        try:
            final = self.provider.chat(
                SYSTEM_PROMPT + "\n\nYou have run out of tool calls. Answer now "
                                "using only what you already retrieved, and say "
                                "the answer is partial if it is.",
                messages, [])
            return AgentResult(answer=final.text, tool_trace=trace, truncated=True)
        except LLMError as exc:
            return AgentResult(
                answer="I gathered the data but could not compose the final "
                       "answer. Try asking a narrower question.",
                tool_trace=trace, truncated=True, error=str(exc))
