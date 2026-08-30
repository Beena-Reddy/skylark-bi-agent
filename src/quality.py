"""
Data quality auditing.

The brief asks the agent to communicate data quality issues to the user. That
only works if the issues are computed rather than remembered, so this module
recalculates them from whatever is on the board right now. If someone fills in
the missing deal values tomorrow, the caveat disappears on its own.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

from .datasource import Dataset


@dataclass
class Finding:
    severity: str          # "high" | "medium" | "low"
    area: str
    message: str
    affected: int = 0

    def __str__(self) -> str:
        return self.message


@dataclass
class QualityReport:
    findings: list[Finding] = field(default_factory=list)
    stats: dict = field(default_factory=dict)

    def add(self, severity: str, area: str, message: str, affected: int = 0) -> None:
        self.findings.append(Finding(severity, area, message, affected))

    def high(self) -> list[Finding]:
        return [f for f in self.findings if f.severity == "high"]

    def as_text(self, limit: int = 12) -> str:
        if not self.findings:
            return "No material data quality issues found."
        order = {"high": 0, "medium": 1, "low": 2}
        ranked = sorted(self.findings, key=lambda f: order.get(f.severity, 3))
        return "\n".join(f"- [{f.severity}] {f.message}" for f in ranked[:limit])


def _pct(n: int, d: int) -> float:
    return 0.0 if d == 0 else 100.0 * n / d


def audit(ds: Dataset) -> QualityReport:
    rep = QualityReport()
    deals, wo = ds.deals, ds.work_orders

    rep.stats = {
        "deal_rows": len(deals),
        "work_order_rows": len(wo),
        "deal_columns_mapped": len(ds.deals_schema.roles),
        "work_order_columns_mapped": len(ds.work_orders_schema.roles),
    }

    # --- missing deal values, split by status, because the split is the story
    if {"status", "value"}.issubset(deals.columns):
        for status in ("Won", "Open", "Dead"):
            sub = deals[deals["status"].astype(str).str.casefold() == status.casefold()]
            if len(sub) == 0:
                continue
            missing = int(sub["value"].isna().sum())
            pct = _pct(missing, len(sub))
            if pct >= 30:
                rep.add(
                    "high" if pct >= 50 else "medium",
                    "deal value",
                    f"{missing} of {len(sub)} '{status}' deals ({pct:.0f}%) have no "
                    f"deal value recorded. Totals for {status.lower()} deals are "
                    f"therefore a floor, not the real figure.",
                    missing,
                )

    # --- status vs stage disagreement
    if {"status", "stage"}.issubset(deals.columns):
        won = deals[deals["status"].astype(str).str.casefold() == "won"]
        if len(won):
            early = won[won["stage"].astype(str).str.contains(
                "lead generated|sales qualified|demo|feasibility",
                case=False, na=False)]
            if len(early):
                rep.add(
                    "high", "stage hygiene",
                    f"{len(early)} deals are marked Won but still sit at an early "
                    f"funnel stage. The stage field is stale on part of the board, "
                    f"so funnel-position analysis is less reliable than "
                    f"won/lost analysis.",
                    len(early),
                )

    # --- work order money completeness
    if "order_value_ex" in wo.columns and len(wo):
        missing = int(wo["order_value_ex"].isna().sum())
        if missing:
            rep.add("low", "order value",
                    f"{missing} of {len(wo)} work orders have no order value.",
                    missing)

    if "receivable" in wo.columns and len(wo):
        neg = int((wo["receivable"] < 0).sum())
        if neg:
            rep.add(
                "medium", "receivables",
                f"{neg} work orders show a negative amount receivable, which "
                f"usually means over-billing or a credit note. They are excluded "
                f"from outstanding-receivable totals unless you ask otherwise.",
                neg,
            )

    # --- the join problem
    if "deal_key" in deals.columns and "deal_key" in wo.columns:
        wo_keys = set(wo["deal_key"].dropna())
        deal_keys = set(deals["deal_key"].dropna())
        orphans = wo_keys - deal_keys
        if orphans:
            rep.add(
                "medium", "cross-board join",
                f"{len(orphans)} deal names on the Work Orders board have no "
                f"match on the Deals board, so those projects cannot be traced "
                f"back to a deal record.",
                len(orphans),
            )
        dupes = deals.groupby("deal_key").size()
        ambiguous = int((dupes > 1).sum())
        if ambiguous:
            rep.add(
                "high", "cross-board join",
                f"{ambiguous} deal names appear on more than one Deals record. "
                f"Deal name is not a unique key, so any figure that joins the two "
                f"boards is approximate and is flagged when reported.",
                ambiguous,
            )

    # --- client codes cannot join
    if "client" in deals.columns and "client" in wo.columns:
        d_sample = deals["client"].dropna().astype(str).head(20).tolist()
        w_sample = wo["client"].dropna().astype(str).head(20).tolist()
        if d_sample and w_sample:
            d_prefix = d_sample[0].rstrip("0123456789_")
            w_prefix = w_sample[0].rstrip("0123456789_")
            if d_prefix != w_prefix:
                rep.add(
                    "high", "cross-board join",
                    f"The two boards use different client code schemes "
                    f"('{w_prefix}...' on Work Orders, '{d_prefix}...' on Deals), "
                    f"so client code cannot be used to link them. Deal name is "
                    f"the only available link.",
                )

    # --- generic null density on important fields
    for label, df, cols in (
        ("Deals", deals, ["sector", "status", "value", "created_date"]),
        ("Work Orders", wo, ["sector", "execution_status", "order_value_ex", "po_date"]),
    ):
        if not len(df):
            continue
        for c in cols:
            if c not in df.columns:
                continue
            missing = int(df[c].isna().sum())
            pct = _pct(missing, len(df))
            if 10 <= pct < 30:
                rep.add("low", "completeness",
                        f"{label}: '{c}' is missing on {missing} rows ({pct:.0f}%).",
                        missing)

    for n in ds.notes:
        rep.add("low", "parsing", n)

    return rep
