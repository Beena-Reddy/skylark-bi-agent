"""
The cleaning layer.

Everything here is driven by what the two real boards actually contain -- see
docs/DECISION_LOG.md for the survey that produced these rules. Two principles:

1. Never silently drop a row. If a value can't be parsed we keep the row and
   null the field, then count it in the quality report so the agent can tell
   the user what it could not use.
2. Every transformation is recorded. `CleanResult.notes` is what lets the agent
   say "3 of those 41 deals had no value recorded" instead of quietly
   under-reporting the total.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import numpy as np
import pandas as pd

from .schema import BoardSchema

# --------------------------------------------------------------------- dates

DATE_FORMATS = [
    "%Y-%m-%d", "%Y-%m-%d %H:%M:%S", "%d/%m/%Y", "%m/%d/%Y", "%d-%m-%Y",
    "%d-%b-%Y", "%d %b %Y", "%b %d, %Y", "%B %d, %Y", "%Y/%m/%d",
    "%d.%m.%Y", "%d %B %Y",
]

MONTHS = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
    "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7,
    "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
}

NULL_TOKENS = {
    "", "-", "--", "n/a", "na", "nil", "none", "null", "nan", "tbd", "tba",
    "not available", "not applicable", "#n/a", "?", ".",
}


def parse_date(value: Any) -> pd.Timestamp | None:
    """Parse one date from any of the shapes the source data uses."""
    if value is None or (isinstance(value, float) and np.isnan(value)):
        return None
    if isinstance(value, (pd.Timestamp, datetime)):
        return pd.Timestamp(value)

    s = str(value).strip()
    if s.lower() in NULL_TOKENS:
        return None

    # Excel serial dates survive some export paths as bare numbers.
    if re.fullmatch(r"\d{5}(\.\d+)?", s):
        try:
            return pd.Timestamp("1899-12-30") + pd.Timedelta(days=float(s))
        except (ValueError, OverflowError):
            return None

    for fmt in DATE_FORMATS:
        try:
            return pd.Timestamp(datetime.strptime(s, fmt))
        except ValueError:
            continue

    # dayfirst=True because this is Indian business data; 03/12/2025 is 3 Dec.
    try:
        parsed = pd.to_datetime(s, dayfirst=True, errors="coerce")
        return None if pd.isna(parsed) else pd.Timestamp(parsed)
    except Exception:
        return None


def parse_month(value: Any) -> int | None:
    """'Dec', 'December' and '12' all mean the same month."""
    if value is None:
        return None
    s = str(value).strip().lower()
    if s in NULL_TOKENS:
        return None
    if s in MONTHS:
        return MONTHS[s]
    if s.isdigit() and 1 <= int(s) <= 12:
        return int(s)
    for name, num in MONTHS.items():
        if s.startswith(name):
            return num
    return None


# -------------------------------------------------------------------- numbers

def parse_money(value: Any) -> float | None:
    """Strip currency symbols, separators and stray text off a number."""
    if value is None or (isinstance(value, float) and np.isnan(value)):
        return None
    if isinstance(value, (int, float, np.number)):
        return float(value)

    s = str(value).strip()
    if s.lower() in NULL_TOKENS:
        return None

    negative = s.startswith("(") and s.endswith(")")   # accounting negatives
    s = s.strip("()")
    s = re.sub(r"(?i)(rs\.?|inr|₹|usd|\$|,|\s)", "", s)

    # Indian shorthand: "12 lakh", "1.4 cr"
    multiplier = 1.0
    m = re.search(r"(?i)(lakhs?|lacs?|crores?|cr|k|m)$", s)
    if m:
        token = m.group(1).lower()
        multiplier = {"lakh": 1e5, "lakhs": 1e5, "lac": 1e5, "lacs": 1e5,
                      "crore": 1e7, "crores": 1e7, "cr": 1e7,
                      "k": 1e3, "m": 1e6}.get(token, 1.0)
        s = s[: m.start()]

    try:
        val = float(s) * multiplier
    except ValueError:
        return None
    return -val if negative else val


QTY_RE = re.compile(r"^\s*([\d,]+(?:\.\d+)?)\s*([a-zA-Z%]*)\s*$")


def parse_quantity(value: Any) -> tuple[float | None, str | None]:
    """'5360 HA' -> (5360.0, 'HA'); '4' -> (4.0, None)."""
    if value is None:
        return None, None
    s = str(value).strip()
    if s.lower() in NULL_TOKENS:
        return None, None
    m = QTY_RE.match(s)
    if not m:
        return None, None
    try:
        num = float(m.group(1).replace(",", ""))
    except ValueError:
        return None, None
    unit = (m.group(2) or "").strip().upper() or None
    return num, unit


# ---------------------------------------------------------------- categorical

def clean_text(value: Any) -> str | None:
    if value is None or (isinstance(value, float) and np.isnan(value)):
        return None
    s = re.sub(r"\s+", " ", str(value)).strip()
    return None if s.lower() in NULL_TOKENS else s


def canonical_label(value: Any) -> str | None:
    """
    Canonical form for grouping. Collapses casing and spacing drift so that
    'BIlled' and 'Billed' land in the same bucket. The original string is kept
    alongside so the agent can quote what the board actually says.
    """
    s = clean_text(value)
    if s is None:
        return None
    s = re.sub(r"[_/]+", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s.title()


STAGE_PREFIX_RE = re.compile(r"^\s*([A-Z])\.\s*")


def parse_stage(value: Any) -> tuple[str | None, str | None]:
    """
    Deal stages are lettered ('E. Proposal/Commercials Sent') which encodes
    funnel order. Return (letter, label). 'Project Completed' has no letter --
    it is the one stage that breaks the convention, so it sorts last.
    """
    s = clean_text(value)
    if s is None:
        return None, None
    m = STAGE_PREFIX_RE.match(s)
    if m:
        return m.group(1).upper(), STAGE_PREFIX_RE.sub("", s).strip()
    return None, s


SECTOR_ALIASES = {
    "renewable": "Renewables", "renewables": "Renewables", "solar": "Renewables",
    "mining": "Mining", "mines": "Mining",
    "railway": "Railways", "railways": "Railways", "rail": "Railways",
    "powerline": "Powerline", "power line": "Powerline", "power": "Powerline",
    "construction": "Construction", "infra": "Construction",
    "manufacturing": "Manufacturing",
    "aviation": "Aviation",
    "security and surveillance": "Security & Surveillance",
    "security & surveillance": "Security & Surveillance",
    "dsp": "DSP",
    "others": "Others", "other": "Others", "misc": "Others",
}

# 'Tender' describes how a deal was procured, not what industry it serves.
# Keeping it in the sector list would corrupt every sector comparison, so it is
# mapped out and flagged. See the Decision Log.
NON_SECTOR_VALUES = {"tender"}


def canonical_sector(value: Any) -> str | None:
    s = clean_text(value)
    if s is None:
        return None
    key = s.lower().strip()
    if key in NON_SECTOR_VALUES:
        return None
    return SECTOR_ALIASES.get(key, s.title())


# ------------------------------------------------------------------- result

@dataclass
class CleanResult:
    df: pd.DataFrame
    notes: list[str] = field(default_factory=list)
    dropped_rows: int = 0
    row_count: int = 0

    def note(self, msg: str) -> None:
        if msg not in self.notes:
            self.notes.append(msg)


def _drop_junk_rows(df: pd.DataFrame, schema: BoardSchema,
                    result: CleanResult) -> pd.DataFrame:
    """
    Remove rows that are repeated header text pasted into the data. The Deals
    export has two of these. They are detected by a cell equalling its own
    column title, not by row position, so this keeps working if more appear.
    """
    if df.empty:
        return df

    header_like = pd.Series(False, index=df.index)
    for col in df.columns:
        if str(col).startswith("__"):
            continue
        matches = df[col].astype(str).str.strip().str.casefold() == str(col).strip().casefold()
        header_like |= matches

    # A single coincidental match is not enough; require two or more.
    counts = pd.Series(0, index=df.index)
    for col in df.columns:
        if str(col).startswith("__"):
            continue
        counts += (df[col].astype(str).str.strip().str.casefold()
                   == str(col).strip().casefold()).astype(int)

    junk = counts >= 2
    if junk.any():
        result.dropped_rows += int(junk.sum())
        result.note(
            f"Removed {int(junk.sum())} row(s) that were repeated header text "
            f"pasted into the data rather than real records."
        )
    return df[~junk].copy()


def normalize_board(raw_rows: list[dict], schema: BoardSchema) -> CleanResult:
    """Turn raw monday.com rows into a typed dataframe keyed by semantic role."""
    result = CleanResult(df=pd.DataFrame(), notes=[])
    if not raw_rows:
        result.note("This board returned no rows.")
        return result

    df = pd.DataFrame(raw_rows)
    df = _drop_junk_rows(df, schema, result)
    result.row_count = len(df)

    out = pd.DataFrame(index=df.index)

    date_roles = {"close_date_actual", "close_date_expected", "created_date",
                  "delivery_date", "po_date", "start_date", "end_date",
                  "last_invoice_date"}
    money_roles = {"value", "order_value_ex", "order_value_inc", "billed_ex",
                   "billed_inc", "collected_inc", "to_bill_ex", "to_bill_inc",
                   "receivable", "qty_ops", "qty_billed", "qty_balance"}
    sector_roles = {"sector"}

    for role, title in schema.roles.items():
        if title not in df.columns:
            continue
        col = df[title]

        if role in date_roles:
            parsed = col.map(parse_date)
            out[role] = pd.to_datetime(parsed, errors="coerce")
            attempted = col.map(lambda v: clean_text(v) is not None).sum()
            failed = int(attempted - out[role].notna().sum())
            if failed > 0:
                result.note(
                    f"'{title}': {failed} value(s) could not be read as a date "
                    f"and were treated as missing."
                )

        elif role in money_roles:
            out[role] = col.map(parse_money)
            attempted = col.map(lambda v: clean_text(v) is not None).sum()
            failed = int(attempted - out[role].notna().sum())
            if failed > 0:
                result.note(
                    f"'{title}': {failed} value(s) were not numeric and were "
                    f"treated as missing."
                )

        elif role in sector_roles:
            out[role] = col.map(canonical_sector)
            dropped = col.map(
                lambda v: (clean_text(v) or "").lower() in NON_SECTOR_VALUES
            ).sum()
            if dropped:
                result.note(
                    f"{int(dropped)} record(s) list 'Tender' in the sector field. "
                    f"That is a procurement route, not an industry, so those "
                    f"records are excluded from sector breakdowns."
                )

        elif role == "stage":
            pairs = col.map(parse_stage)
            out["stage_letter"] = pairs.map(lambda p: p[0])
            out["stage"] = pairs.map(lambda p: p[1])

        elif role == "qty_po":
            pairs = col.map(parse_quantity)
            out["qty_po"] = pairs.map(lambda p: p[0])
            out["qty_po_unit"] = pairs.map(lambda p: p[1])
            mixed = out["qty_po_unit"].dropna().nunique()
            if mixed > 1:
                units = sorted(out["qty_po_unit"].dropna().unique())
                result.note(
                    f"'{title}' mixes units ({', '.join(units)}) with bare "
                    f"numbers, so quantities are not comparable across rows and "
                    f"are never summed."
                )

        elif role in {"last_executed_month", "billing_month"}:
            out[role] = col.map(clean_text)
            out[f"{role}_num"] = col.map(parse_month)

        elif role in {"status", "execution_status", "invoice_status",
                      "wo_status", "billing_status", "nature_of_work",
                      "document_type", "probability", "product",
                      "type_of_work", "platform"}:
            out[role] = col.map(canonical_label)
            out[f"{role}_raw"] = col.map(clean_text)

        else:
            out[role] = col.map(clean_text)

    # Join key. Names collide across boards, so this is deliberately a *match*
    # key and not a unique id -- analytics treats it as one-to-many.
    if "deal_name" in out.columns:
        out["deal_key"] = (out["deal_name"].astype("string")
                           .str.strip().str.casefold())

    for passthrough in ("__item_id", "__item_name"):
        if passthrough in df.columns:
            out[passthrough] = df[passthrough]

    result.df = out.reset_index(drop=True)
    return result
