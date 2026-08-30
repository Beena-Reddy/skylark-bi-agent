"""
The leadership update.

My reading of the optional requirement: an executive does not want a chatbot
transcript, they want the five things they would have asked for anyway,
assembled in one pass, with an explicit statement of how much to trust each
number. So this is computed deterministically from the analytics layer -- the
model does not author the figures, it only introduces them if the user is in a
conversation. That way the same briefing is reproducible and quotable in a board
pack.

Structure: where we stand, what moved, what is at risk, what needs a decision,
and how confident we are in the above.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

import pandas as pd

from .analytics import (
    _date_window, inr, operational_metrics, pipeline_summary, revenue_summary,
    sector_performance,
)
from .datasource import Dataset
from .quality import audit


def leadership_briefing(ds: Dataset, period: str | None = None) -> dict:
    start, end, period_label = _date_window(period)
    today = pd.Timestamp(datetime.now().date())

    pipeline = pipeline_summary(ds, status="Open")
    booked = revenue_summary(ds, basis="order_value", period=period)
    billed = revenue_summary(ds, basis="billed", period=period)
    collected = revenue_summary(ds, basis="collected", period=period)
    ops = operational_metrics(ds, period=period)
    sectors = sector_performance(ds, period=period)
    quality = audit(ds)

    # ---- where we stand
    headline: dict[str, Any] = {
        "open_pipeline_value": pipeline.get("total_value_readable"),
        "open_deal_count": pipeline.get("deal_count"),
        "order_value_booked": booked.get("total_readable"),
        "billed": billed.get("total_readable"),
        "collected": collected.get("total_readable"),
        "work_orders_in_period": booked.get("work_order_count"),
    }

    # ---- what is at risk
    risks: list[str] = []
    overdue_delivery = ops.get("overdue_delivery") or {}
    if overdue_delivery.get("count"):
        risks.append(
            f"{overdue_delivery['count']} work orders are past their planned end "
            f"date without being marked complete, covering "
            f"{overdue_delivery.get('value_readable')} of order value."
        )
    overdue_deals = pipeline.get("overdue_open_deals") or {}
    if overdue_deals.get("count"):
        risks.append(
            f"{overdue_deals['count']} open deals worth "
            f"{overdue_deals.get('value_readable')} have passed their expected "
            f"close date and are still open."
        )
    receivables = ops.get("receivables") or {}
    if receivables.get("outstanding"):
        risks.append(
            f"{receivables.get('outstanding_readable')} is outstanding across "
            f"{receivables.get('work_orders_with_balance')} work orders."
        )
    if billed.get("unbilled_readable") and billed.get("billed_vs_booked_pct") is not None:
        risks.append(
            f"Only {billed['billed_vs_booked_pct']}% of booked value has been "
            f"invoiced; {billed['unbilled_readable']} remains unbilled."
        )

    # ---- sector movement, top and bottom
    ranked = [s for s in sectors.get("sectors", []) if s.get("order_value")]
    movement: list[str] = []
    for s in ranked[:3]:
        bits = [f"{s['sector']}: {s.get('order_value_readable')} in order value"]
        if s.get("work_orders"):
            bits.append(f"{s['work_orders']} work orders")
        if s.get("win_rate_pct") is not None:
            bits.append(f"{s['win_rate_pct']}% win rate")
        if s.get("completion_rate_pct") is not None:
            bits.append(f"{s['completion_rate_pct']}% completed")
        movement.append(", ".join(bits))

    weak = [s for s in sectors.get("sectors", [])
            if s.get("win_rate_pct") is not None and s["win_rate_pct"] < 40
            and (s.get("deals_total") or 0) >= 5]
    for s in weak[:2]:
        movement.append(
            f"{s['sector']} is converting poorly: {s['win_rate_pct']}% win rate "
            f"across {s.get('deals_total')} deals."
        )

    # ---- decisions needed: derived from the highest-severity quality findings
    decisions: list[str] = []
    for f in quality.high():
        decisions.append(f.message)
    if not decisions:
        decisions.append("No blocking data issues. The figures above can be used "
                         "as reported.")

    return {
        "generated_at": str(today.date()),
        "period": period_label,
        "where_we_stand": headline,
        "sector_movement": movement,
        "risks": risks,
        "needs_a_decision": decisions[:4],
        "data_confidence": {
            "summary": (
                f"{quality.stats.get('deal_rows', 0)} deals and "
                f"{quality.stats.get('work_order_rows', 0)} work orders read live "
                f"from {ds.source}."
            ),
            "issues": [f.message for f in quality.findings[:8]],
        },
        "caveats": (pipeline.get("caveats", []) + billed.get("caveats", []))[:6],
    }


def briefing_to_markdown(b: dict) -> str:
    """Render the briefing for display and for copy-paste into a deck."""
    if "error" in b:
        return f"Could not build the briefing: {b['error']}"

    ws = b.get("where_we_stand", {})
    lines = [
        f"# Leadership update",
        f"_{b.get('period', 'all time')} · generated {b.get('generated_at', '')}_",
        "",
        "## Where we stand",
        f"- **Open pipeline:** {ws.get('open_pipeline_value') or 'not available'} "
        f"across {ws.get('open_deal_count') or 0} open deals",
        f"- **Order value booked:** {ws.get('order_value_booked') or 'not available'} "
        f"across {ws.get('work_orders_in_period') or 0} work orders",
        f"- **Billed:** {ws.get('billed') or 'not available'}",
        f"- **Collected:** {ws.get('collected') or 'not available'}",
    ]

    if b.get("sector_movement"):
        lines += ["", "## Sector performance"]
        lines += [f"- {m}" for m in b["sector_movement"]]

    if b.get("risks"):
        lines += ["", "## What is at risk"]
        lines += [f"- {r}" for r in b["risks"]]

    if b.get("needs_a_decision"):
        lines += ["", "## Needs a decision"]
        lines += [f"- {d}" for d in b["needs_a_decision"]]

    dc = b.get("data_confidence", {})
    lines += ["", "## How much to trust this", f"{dc.get('summary', '')}"]
    if dc.get("issues"):
        lines += [""] + [f"- {i}" for i in dc["issues"]]

    return "\n".join(lines)
