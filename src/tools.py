"""
The tools the model is allowed to call, and the dispatcher that runs them.

Schemas are written in the neutral subset that both Gemini and Groq accept
(type/properties/description/enum/required). Descriptions matter more than
usual here: they are the only place the model learns that revenue lives on one
board and pipeline on the other.
"""
from __future__ import annotations

import json
from typing import Any, Callable

from . import analytics
from .datasource import Dataset

PERIOD_DESC = (
    "Optional time window in plain words: 'this quarter', 'last quarter', "
    "'last 3 months', 'last 90 days', 'this year', 'last year', or 'all time'. "
    "Quarters follow the Indian financial year (April to March). Leave it out "
    "for an all-time figure -- do not invent a period the user did not mention."
)

TOOL_SCHEMAS: list[dict] = [
    {
        "name": "get_data_overview",
        "description": (
            "Start here when you are unsure what the boards contain. Returns row "
            "counts, which columns were understood, the list of sectors, deal "
            "statuses, and the date range covered. Cheap. Call it before "
            "guessing at a filter value."
        ),
        "parameters": {"type": "object", "properties": {}},
    },
    {
        "name": "list_field_values",
        "description": (
            "List the actual distinct values of one field with their counts. Use "
            "this before filtering on a value you are not certain exists, for "
            "example to check whether the board says 'Renewables' or 'Renewable'."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "board": {"type": "string", "enum": ["deals", "work_orders"],
                          "description": "Which board to inspect."},
                "field": {"type": "string",
                          "description": "Field name, e.g. sector, status, "
                                         "stage, execution_status, owner."},
            },
            "required": ["board", "field"],
        },
    },
    {
        "name": "pipeline_summary",
        "description": (
            "Sales pipeline from the DEALS board: deal counts, value, breakdown "
            "by stage, status, sector and probability, plus open deals that are "
            "past their expected close date. Use for questions about pipeline, "
            "funnel, open deals, win rates or forecasting. Do NOT use it for "
            "revenue actually earned -- most won deals have no value recorded, "
            "so use revenue_summary for money."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "sector": {"type": "string",
                           "description": "Filter to one sector, e.g. Mining, "
                                          "Renewables, Railways, Powerline."},
                "status": {"type": "string",
                           "description": "Filter to one deal status: Open, Won, "
                                          "Dead, On Hold."},
                "owner": {"type": "string",
                          "description": "Filter to one owner code, e.g. OWNER_003."},
                "period": {"type": "string", "description": PERIOD_DESC},
            },
        },
    },
    {
        "name": "revenue_summary",
        "description": (
            "Money, from the WORK ORDERS board, which is the reliable source for "
            "financials. Choose a basis: 'order_value' for work won/booked, "
            "'billed' for invoiced, 'collected' for cash received, 'receivable' "
            "for outstanding. Use for any question about revenue, billing, "
            "collections or outstanding amounts."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "basis": {"type": "string",
                          "enum": ["order_value", "billed", "collected", "receivable"],
                          "description": "Which money figure to report. Default 'billed'."},
                "sector": {"type": "string", "description": "Filter to one sector."},
                "period": {"type": "string", "description": PERIOD_DESC},
            },
        },
    },
    {
        "name": "sector_performance",
        "description": (
            "Compare every sector across both boards at once: deal counts, win "
            "rate, open pipeline, work orders, order value, billed value and "
            "completion rate. Use for 'which sector is doing best', 'how does "
            "mining compare to renewables', or any sector ranking question."
        ),
        "parameters": {
            "type": "object",
            "properties": {"period": {"type": "string", "description": PERIOD_DESC}},
        },
    },
    {
        "name": "operational_metrics",
        "description": (
            "Delivery and billing health from the WORK ORDERS board: execution "
            "status breakdown, invoice status, work orders past their end date "
            "that are not complete, outstanding receivables, and mix of work "
            "types. Use for questions about execution, delays, project status "
            "or collections risk."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "sector": {"type": "string", "description": "Filter to one sector."},
                "period": {"type": "string", "description": PERIOD_DESC},
            },
        },
    },
    {
        "name": "deal_lookup",
        "description": (
            "Trace one named deal across both boards. Returns every matching deal "
            "record and every matching work order. Deal names are NOT unique on "
            "these boards, so this may return several unrelated deals sharing a "
            "codename -- the response says so when that happens."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "The deal name to look up."},
            },
            "required": ["name"],
        },
    },
    {
        "name": "data_quality_report",
        "description": (
            "Full audit of what is missing, contradictory or unreliable on the "
            "boards right now. Call this when the user asks how trustworthy the "
            "data is, or when an answer you are about to give depends heavily on "
            "a field you suspect is incomplete."
        ),
        "parameters": {"type": "object", "properties": {}},
    },
    {
        "name": "leadership_briefing",
        "description": (
            "Generate the full leadership update: headline metrics, pipeline "
            "movement, sector performance, delivery risks, collections and an "
            "explicit data-confidence section. Use when the user asks for a "
            "board update, weekly summary, leadership report or 'prepare "
            "something for the leadership meeting'."
        ),
        "parameters": {
            "type": "object",
            "properties": {"period": {"type": "string", "description": PERIOD_DESC}},
        },
    },
]


def build_dispatcher(ds: Dataset) -> dict[str, Callable[..., Any]]:
    from .briefing import leadership_briefing

    return {
        "get_data_overview": lambda **k: analytics.get_data_overview(ds),
        "list_field_values": lambda **k: analytics.list_field_values(ds, **k),
        "pipeline_summary": lambda **k: analytics.pipeline_summary(ds, **k),
        "revenue_summary": lambda **k: analytics.revenue_summary(ds, **k),
        "sector_performance": lambda **k: analytics.sector_performance(ds, **k),
        "operational_metrics": lambda **k: analytics.operational_metrics(ds, **k),
        "deal_lookup": lambda **k: analytics.deal_lookup(ds, **k),
        "data_quality_report": lambda **k: analytics.data_quality_report(ds),
        "leadership_briefing": lambda **k: leadership_briefing(ds, **k),
    }


def run_tool(ds: Dataset, name: str, arguments: dict) -> str:
    """
    Execute one tool call and return JSON text for the model.

    A failing tool must never kill the conversation: the model gets the error
    back as a normal result and can recover, usually by calling
    list_field_values to find the value it guessed wrong.
    """
    dispatch = build_dispatcher(ds)
    fn = dispatch.get(name)
    if fn is None:
        return json.dumps({"error": f"No such tool '{name}'.",
                           "available": sorted(dispatch)})

    clean_args = {k: v for k, v in (arguments or {}).items()
                  if v not in (None, "", "null")}
    try:
        result = fn(**clean_args)
    except TypeError as exc:
        return json.dumps({"error": f"Wrong arguments for {name}: {exc}"})
    except Exception as exc:  # noqa: BLE001 - the model should see any failure
        return json.dumps({"error": f"{name} failed: {exc.__class__.__name__}: {exc}"})

    return json.dumps(result, default=str)
