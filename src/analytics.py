"""
The analytical work, expressed as plain functions.

Each function is a tool the model can call. They all return a dict rather than
prose, because the model writes the prose and the numbers should not pass
through a language model on their way out of pandas.

Every function that can be distorted by missing data returns a `caveats` list.
The agent is instructed to surface those, which is how "revenue was 4.2 crore"
becomes "at least 4.2 crore, across the 64 of 165 won deals that have a value".
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

import numpy as np
import pandas as pd

from .datasource import Dataset

# Indian financial year: 1 April to 31 March. Used for "this quarter"/"FY"
# questions. Documented in the Decision Log as an assumption.
FY_START_MONTH = 4


# ------------------------------------------------------------------ helpers

def _r(x: Any) -> float | None:
    if x is None or (isinstance(x, float) and (np.isnan(x) or np.isinf(x))):
        return None
    return round(float(x), 2)


def inr(x: float | None) -> str:
    """Format in the Indian convention, because the audience is Indian."""
    if x is None:
        return "not available"
    x = float(x)
    sign = "-" if x < 0 else ""
    x = abs(x)
    if x >= 1e7:
        return f"{sign}Rs {x / 1e7:,.2f} crore"
    if x >= 1e5:
        return f"{sign}Rs {x / 1e5:,.2f} lakh"
    return f"{sign}Rs {x:,.0f}"


def fiscal_year_of(ts: pd.Timestamp) -> str:
    if pd.isna(ts):
        return ""
    y = ts.year if ts.month >= FY_START_MONTH else ts.year - 1
    return f"FY{str(y)[-2:]}-{str(y + 1)[-2:]}"


def fiscal_quarter_of(ts: pd.Timestamp) -> str:
    if pd.isna(ts):
        return ""
    q = ((ts.month - FY_START_MONTH) % 12) // 3 + 1
    return f"Q{q} {fiscal_year_of(ts)}"


def _date_window(period: str | None,
                 today: pd.Timestamp | None = None) -> tuple[pd.Timestamp | None,
                                                             pd.Timestamp | None,
                                                             str]:
    """Turn 'this quarter' / 'last 90 days' / 'FY25-26' into a date range."""
    if not period:
        return None, None, "all time"
    today = today or pd.Timestamp(datetime.now().date())
    p = period.lower().strip()

    if p in ("all", "all time", "ever"):
        return None, None, "all time"

    if "quarter" in p:
        q_start_month = FY_START_MONTH + 3 * (((today.month - FY_START_MONTH) % 12) // 3)
        year = today.year if q_start_month <= 12 else today.year + 1
        q_start_month = ((q_start_month - 1) % 12) + 1
        start = pd.Timestamp(year=year if q_start_month <= today.month or today.month < FY_START_MONTH
                             else today.year, month=q_start_month, day=1)
        if start > today:
            start = start - pd.DateOffset(years=1)
        if "last" in p or "previous" in p:
            end = start - pd.Timedelta(days=1)
            start = start - pd.DateOffset(months=3)
            return start, end, f"{fiscal_quarter_of(start)} (previous quarter)"
        end = start + pd.DateOffset(months=3) - pd.Timedelta(days=1)
        return start, end, f"{fiscal_quarter_of(start)} (current quarter)"

    if "month" in p:
        n = 1
        for token in p.split():
            if token.isdigit():
                n = int(token)
        start = today - pd.DateOffset(months=n)
        return start, today, f"last {n} month(s)"

    if "day" in p:
        n = 30
        for token in p.split():
            if token.isdigit():
                n = int(token)
        return today - pd.Timedelta(days=n), today, f"last {n} days"

    if p.startswith("fy") or "year" in p:
        if "last" in p or "previous" in p:
            anchor = today - pd.DateOffset(years=1)
        else:
            anchor = today
        y = anchor.year if anchor.month >= FY_START_MONTH else anchor.year - 1
        start = pd.Timestamp(year=y, month=FY_START_MONTH, day=1)
        end = start + pd.DateOffset(years=1) - pd.Timedelta(days=1)
        return start, end, fiscal_year_of(start)

    return None, None, "all time"


def _filter(df: pd.DataFrame, sector: str | None = None,
            owner: str | None = None,
            date_col: str | None = None,
            start: pd.Timestamp | None = None,
            end: pd.Timestamp | None = None) -> pd.DataFrame:
    out = df
    if sector and "sector" in out.columns:
        out = out[out["sector"].astype(str).str.casefold()
                  == str(sector).strip().casefold()]
    if owner and "owner" in out.columns:
        out = out[out["owner"].astype(str).str.casefold()
                  == str(owner).strip().casefold()]
    if date_col and date_col in out.columns and (start is not None or end is not None):
        col = out[date_col]
        if start is not None:
            out = out[col >= start]
            col = out[date_col]
        if end is not None:
            out = out[col <= end]
    return out


# -------------------------------------------------------------------- tools

def get_data_overview(ds: Dataset) -> dict:
    """What is on the boards. Cheap orientation call for the agent."""
    d, w = ds.deals, ds.work_orders
    out: dict[str, Any] = {
        "source": ds.source,
        "deals": {
            "rows": len(d),
            "columns_understood": sorted(ds.deals_schema.roles.keys()),
            "columns_ignored": ds.deals_schema.unmapped,
        },
        "work_orders": {
            "rows": len(w),
            "columns_understood": sorted(ds.work_orders_schema.roles.keys()),
            "columns_ignored": ds.work_orders_schema.unmapped,
        },
    }
    if "status" in d.columns:
        out["deals"]["statuses"] = d["status"].value_counts(dropna=False).to_dict()
    if "sector" in d.columns:
        out["deals"]["sectors"] = sorted(x for x in d["sector"].dropna().unique())
    if "sector" in w.columns:
        out["work_orders"]["sectors"] = sorted(x for x in w["sector"].dropna().unique())
    if "created_date" in d.columns and d["created_date"].notna().any():
        out["deals"]["date_range"] = {
            "earliest": str(d["created_date"].min().date()),
            "latest": str(d["created_date"].max().date()),
        }
    if "po_date" in w.columns and w["po_date"].notna().any():
        out["work_orders"]["po_date_range"] = {
            "earliest": str(w["po_date"].min().date()),
            "latest": str(w["po_date"].max().date()),
        }
    return out


def list_field_values(ds: Dataset, board: str, field: str) -> dict:
    """Lets the agent check what a filter value should be before filtering."""
    df = ds.deals if board == "deals" else ds.work_orders
    if field not in df.columns:
        available = [c for c in df.columns if not c.startswith("__")]
        return {"error": f"'{field}' is not a field on the {board} board.",
                "available_fields": available}
    vc = df[field].value_counts(dropna=False)
    return {"board": board, "field": field,
            "values": {str(k): int(v) for k, v in vc.head(40).items()},
            "distinct_count": int(df[field].nunique(dropna=True))}


def pipeline_summary(ds: Dataset, sector: str | None = None,
                     status: str | None = None,
                     owner: str | None = None,
                     period: str | None = None) -> dict:
    """
    Open pipeline health from the Deals board.

    'period' filters on created date by default. Pipeline questions are usually
    about what is open *now* regardless of when it was created, so period is
    optional and the agent is told not to invent one.
    """
    d = ds.deals
    if d.empty:
        return {"error": "The Deals board returned no rows."}

    start, end, period_label = _date_window(period)
    sub = _filter(d, sector=sector, owner=owner,
                  date_col="created_date", start=start, end=end)

    if status:
        sub = sub[sub["status"].astype(str).str.casefold()
                  == str(status).strip().casefold()]

    caveats: list[str] = []
    total = len(sub)
    if total == 0:
        return {"deal_count": 0, "filters": {"sector": sector, "status": status,
                                             "owner": owner, "period": period_label},
                "caveats": ["No deals matched those filters."]}

    with_value = sub[sub["value"].notna()] if "value" in sub.columns else sub.iloc[0:0]
    missing_value = total - len(with_value)
    if missing_value:
        caveats.append(
            f"{missing_value} of {total} matching deals have no deal value on "
            f"the board, so the value totals below cover only "
            f"{len(with_value)} deals and understate the true figure."
        )

    result: dict[str, Any] = {
        "filters": {"sector": sector, "status": status, "owner": owner,
                    "period": period_label},
        "deal_count": total,
        "deals_with_value": len(with_value),
        "total_value": _r(with_value["value"].sum()) if len(with_value) else None,
        "total_value_readable": inr(with_value["value"].sum()) if len(with_value) else None,
        "median_value": _r(with_value["value"].median()) if len(with_value) else None,
        "largest_deal_value": _r(with_value["value"].max()) if len(with_value) else None,
    }

    if "status" in sub.columns:
        result["by_status"] = sub["status"].value_counts(dropna=False).to_dict()
    if "stage" in sub.columns:
        stage_group = sub.groupby(
            [sub["stage_letter"].fillna("Z"), sub["stage"].fillna("Unknown")]
        ).agg(count=("stage", "size"),
              value=("value", "sum")).reset_index()
        stage_group = stage_group.sort_values("stage_letter")
        result["by_stage"] = [
            {"stage": r["stage"], "count": int(r["count"]),
             "value_readable": inr(r["value"]) if r["value"] else None}
            for _, r in stage_group.iterrows()
        ]
    if "probability" in sub.columns and sub["probability"].notna().any():
        result["by_probability"] = sub["probability"].value_counts(dropna=False).to_dict()
        unknown_prob = int(sub["probability"].isna().sum())
        if unknown_prob:
            caveats.append(
                f"{unknown_prob} of {total} deals have no closure probability set, "
                f"so any weighted forecast would be based on a minority of the pipeline."
            )
    if "sector" in sub.columns and not sector:
        by_sector = sub.groupby("sector").agg(
            count=("sector", "size"), value=("value", "sum")).reset_index()
        by_sector = by_sector.sort_values("value", ascending=False)
        result["by_sector"] = [
            {"sector": r["sector"], "deals": int(r["count"]),
             "value_readable": inr(r["value"])}
            for _, r in by_sector.iterrows()
        ]

    # Ageing: open deals whose expected close date has already passed
    if "close_date_expected" in sub.columns:
        today = pd.Timestamp(datetime.now().date())
        open_only = sub[sub["status"].astype(str).str.casefold() == "open"] \
            if "status" in sub.columns else sub
        overdue = open_only[open_only["close_date_expected"].notna()
                            & (open_only["close_date_expected"] < today)]
        if len(overdue):
            result["overdue_open_deals"] = {
                "count": len(overdue),
                "value_readable": inr(overdue["value"].sum()),
                "note": "Open deals whose expected close date has already passed.",
            }

    result["caveats"] = caveats
    return result


def revenue_summary(ds: Dataset, sector: str | None = None,
                    period: str | None = None,
                    basis: str = "billed") -> dict:
    """
    Money, from the Work Orders board.

    basis:
      order_value -- value of work orders received (bookings)
      billed      -- value actually invoiced
      collected   -- cash received
      receivable  -- still outstanding
    The Deals board is deliberately not used for revenue: most won deals there
    have no value recorded, so it would badly understate the number.
    """
    w = ds.work_orders
    if w.empty:
        return {"error": "The Work Orders board returned no rows."}

    basis_map = {
        "order_value": ("order_value_ex", "po_date", "order value (excl GST)"),
        "billed": ("billed_inc", "last_invoice_date", "billed value (incl GST)"),
        "collected": ("collected_inc", "last_invoice_date", "collections (incl GST)"),
        "receivable": ("receivable", "po_date", "amount receivable"),
    }
    if basis not in basis_map:
        return {"error": f"basis must be one of {sorted(basis_map)}",
                "received": basis}

    value_col, date_col, label = basis_map[basis]
    if value_col not in w.columns:
        return {"error": f"The Work Orders board has no column for {label}."}

    start, end, period_label = _date_window(period)
    sub = _filter(w, sector=sector, date_col=date_col, start=start, end=end)

    caveats: list[str] = []
    if start is not None:
        undated = int(w[date_col].isna().sum())
        if undated:
            caveats.append(
                f"{undated} work orders have no {date_col.replace('_', ' ')} and "
                f"fall outside any date filter, so they are not counted in this "
                f"period figure."
            )

    values = sub[value_col].dropna()
    missing = len(sub) - len(values)
    if missing:
        caveats.append(f"{missing} of {len(sub)} matching work orders have no "
                       f"{label} recorded.")

    result: dict[str, Any] = {
        "basis": label,
        "filters": {"sector": sector, "period": period_label},
        "work_order_count": len(sub),
        "total": _r(values.sum()),
        "total_readable": inr(values.sum()),
        "average": _r(values.mean()) if len(values) else None,
        "median": _r(values.median()) if len(values) else None,
    }

    if "sector" in sub.columns and not sector:
        g = sub.groupby("sector")[value_col].agg(["sum", "count"]).reset_index()
        g = g.sort_values("sum", ascending=False)
        result["by_sector"] = [
            {"sector": r["sector"], "work_orders": int(r["count"]),
             "total_readable": inr(r["sum"]), "total": _r(r["sum"])}
            for _, r in g.iterrows()
        ]

    if basis == "billed" and "order_value_inc" in sub.columns:
        booked = sub["order_value_inc"].sum()
        billed = sub["billed_inc"].sum()
        if booked:
            result["billed_vs_booked_pct"] = round(100 * billed / booked, 1)
            result["unbilled_readable"] = inr(booked - billed)

    result["caveats"] = caveats
    return result


def sector_performance(ds: Dataset, period: str | None = None) -> dict:
    """Both boards side by side, per sector: pipeline in, delivery out."""
    d, w = ds.deals, ds.work_orders
    start, end, period_label = _date_window(period)

    rows: dict[str, dict[str, Any]] = {}

    if "sector" in d.columns:
        dsub = _filter(d, date_col="created_date", start=start, end=end)
        for sector, grp in dsub.groupby("sector"):
            entry = rows.setdefault(sector, {"sector": sector})
            entry["deals_total"] = len(grp)
            if "status" in grp.columns:
                won = grp[grp["status"].astype(str).str.casefold() == "won"]
                dead = grp[grp["status"].astype(str).str.casefold() == "dead"]
                open_ = grp[grp["status"].astype(str).str.casefold() == "open"]
                entry["deals_won"] = len(won)
                entry["deals_lost"] = len(dead)
                entry["deals_open"] = len(open_)
                decided = len(won) + len(dead)
                entry["win_rate_pct"] = (round(100 * len(won) / decided, 1)
                                         if decided else None)
                entry["open_pipeline_readable"] = inr(open_["value"].sum())

    if "sector" in w.columns:
        wsub = _filter(w, date_col="po_date", start=start, end=end)
        for sector, grp in wsub.groupby("sector"):
            entry = rows.setdefault(sector, {"sector": sector})
            entry["work_orders"] = len(grp)
            if "order_value_ex" in grp.columns:
                entry["order_value_readable"] = inr(grp["order_value_ex"].sum())
                entry["order_value"] = _r(grp["order_value_ex"].sum())
            if "billed_inc" in grp.columns:
                entry["billed_readable"] = inr(grp["billed_inc"].sum())
            if "execution_status" in grp.columns:
                completed = grp[grp["execution_status"].astype(str)
                                .str.contains("complet", case=False, na=False)]
                entry["completion_rate_pct"] = (round(100 * len(completed) / len(grp), 1)
                                                if len(grp) else None)

    ordered = sorted(rows.values(),
                     key=lambda r: r.get("order_value") or 0, reverse=True)
    return {
        "period": period_label,
        "sectors": ordered,
        "caveats": [
            "Win rate counts only decided deals (Won plus Dead); open deals are "
            "excluded from the denominator.",
            "Deal counts come from the Deals board and work order figures from "
            "the Work Orders board. The two are not joined here, so a sector's "
            "deal count and work order count are independent measures.",
        ],
    }


def operational_metrics(ds: Dataset, sector: str | None = None,
                        period: str | None = None) -> dict:
    """Delivery and billing health from the Work Orders board."""
    w = ds.work_orders
    if w.empty:
        return {"error": "The Work Orders board returned no rows."}

    start, end, period_label = _date_window(period)
    sub = _filter(w, sector=sector, date_col="po_date", start=start, end=end)
    caveats: list[str] = []
    today = pd.Timestamp(datetime.now().date())

    result: dict[str, Any] = {
        "filters": {"sector": sector, "period": period_label},
        "work_order_count": len(sub),
    }

    if "execution_status" in sub.columns:
        result["execution_status"] = sub["execution_status"].value_counts(dropna=False).to_dict()
        unknown = int(sub["execution_status"].isna().sum())
        if unknown:
            caveats.append(f"{unknown} work orders have no execution status set.")

    if "invoice_status" in sub.columns:
        result["invoice_status"] = sub["invoice_status"].value_counts(dropna=False).to_dict()
        blank = int(sub["invoice_status"].isna().sum())
        if blank:
            caveats.append(
                f"{blank} of {len(sub)} work orders have a blank invoice status, "
                f"so billing-completion figures cover only the rest."
            )

    # Overdue delivery: end date passed but not completed
    if {"end_date", "execution_status"}.issubset(sub.columns):
        late = sub[(sub["end_date"].notna()) & (sub["end_date"] < today)
                   & (~sub["execution_status"].astype(str)
                      .str.contains("complet", case=False, na=False))]
        result["overdue_delivery"] = {
            "count": len(late),
            "value_readable": inr(late["order_value_ex"].sum())
            if "order_value_ex" in late.columns else None,
            "note": "Probable end date has passed and execution is not marked complete.",
        }

    if "receivable" in sub.columns:
        pos = sub[sub["receivable"] > 0]
        neg = sub[sub["receivable"] < 0]
        result["receivables"] = {
            "outstanding_readable": inr(pos["receivable"].sum()),
            "outstanding": _r(pos["receivable"].sum()),
            "work_orders_with_balance": len(pos),
        }
        if len(neg):
            caveats.append(
                f"{len(neg)} work orders show a negative receivable (likely "
                f"over-billing or credit notes), excluded from the outstanding total."
            )

    if "nature_of_work" in sub.columns:
        result["nature_of_work"] = sub["nature_of_work"].value_counts(dropna=False).to_dict()

    result["caveats"] = caveats
    return result


def deal_lookup(ds: Dataset, name: str) -> dict:
    """
    Trace one deal across both boards.

    Deal name is the only available link and it is not unique, so this returns
    every candidate and says so rather than picking one.
    """
    key = str(name).strip().casefold()
    d, w = ds.deals, ds.work_orders

    d_hits = d[d["deal_key"] == key] if "deal_key" in d.columns else d.iloc[0:0]
    w_hits = w[w["deal_key"] == key] if "deal_key" in w.columns else w.iloc[0:0]

    if d_hits.empty and w_hits.empty:
        candidates = []
        if "deal_name" in d.columns:
            candidates = [n for n in d["deal_name"].dropna().unique()
                          if key in str(n).casefold()][:8]
        return {"found": False, "searched_for": name,
                "similar_names": candidates}

    def _rows(df: pd.DataFrame, cols: list[str]) -> list[dict]:
        present = [c for c in cols if c in df.columns]
        out = []
        for _, r in df[present].iterrows():
            row = {}
            for c in present:
                v = r[c]
                if pd.isna(v):
                    continue
                row[c] = str(v.date()) if isinstance(v, pd.Timestamp) else (
                    _r(v) if isinstance(v, (int, float, np.number)) else str(v))
            out.append(row)
        return out

    result: dict[str, Any] = {
        "found": True,
        "searched_for": name,
        "deal_records": _rows(d_hits, ["deal_name", "client", "owner", "status",
                                       "stage", "value", "sector", "probability",
                                       "created_date", "close_date_expected"]),
        "work_order_records": _rows(w_hits, ["deal_name", "client", "wo_id",
                                             "sector", "execution_status",
                                             "order_value_ex", "billed_inc",
                                             "receivable", "po_date",
                                             "start_date", "end_date"]),
        "caveats": [],
    }
    if len(d_hits) > 1:
        result["caveats"].append(
            f"'{name}' matches {len(d_hits)} separate deal records with different "
            f"clients and values. Deal name is not a unique identifier on these "
            f"boards, so these may be unrelated deals that share a codename."
        )
    if not d_hits.empty and not w_hits.empty and len(d_hits) > 1:
        result["caveats"].append(
            "Because the name is ambiguous, the work orders below cannot be "
            "attributed to one specific deal record with confidence."
        )
    if d_hits.empty:
        result["caveats"].append(
            "This name exists on the Work Orders board but not on the Deals board."
        )
    return result


def data_quality_report(ds: Dataset) -> dict:
    from .quality import audit
    rep = audit(ds)
    return {
        "row_counts": rep.stats,
        "findings": [
            {"severity": f.severity, "area": f.area, "issue": f.message}
            for f in rep.findings
        ],
    }
