"""
Maps whatever column titles a board happens to have onto the semantic roles the
analytics layer needs.

Why this exists: the brief says the agent must query monday.com dynamically and
must not hardcode the data. Column *ids* on monday.com are generated at import
time (text_mkq1a2 and friends) and differ for every account, so they cannot be
hardcoded even if we wanted to. Column *titles* come from the spreadsheet header
and are stable, human-readable, and what a founder would actually say out loud.

So: fetch the schema at runtime, match titles to roles with the patterns below,
and let everything downstream work in roles. If someone renames "Sector" to
"Vertical" on the board, we add one pattern here instead of touching the
analytics.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

# Ordered: the first pattern that matches a title wins, so put the specific
# patterns above the greedy ones.
DEALS_ROLES: list[tuple[str, str]] = [
    ("deal_name",        r"^deal\s*name"),
    ("owner",            r"owner"),
    ("client",           r"client\s*code|customer"),
    ("status",           r"^deal\s*status$|^status$"),
    ("close_date_actual", r"close\s*date\s*\(a\)|actual\s*close"),
    ("probability",      r"probability"),
    ("value",            r"deal\s*value|masked\s*deal\s*value|^value$"),
    ("close_date_expected", r"tentative\s*close|expected\s*close"),
    ("stage",            r"deal\s*stage|^stage$"),
    ("product",          r"product"),
    ("sector",           r"sector"),
    ("created_date",     r"created\s*date|^created$"),
]

WORK_ORDER_ROLES: list[tuple[str, str]] = [
    ("deal_name",        r"deal\s*name"),
    ("client",           r"customer\s*name\s*code|client"),
    ("wo_id",            r"serial|work\s*order\s*id"),
    ("nature_of_work",   r"nature\s*of\s*work"),
    ("last_executed_month", r"last\s*executed\s*month"),
    ("execution_status", r"execution\s*status"),
    ("delivery_date",    r"data\s*delivery\s*date|delivery\s*date"),
    ("po_date",          r"date\s*of\s*po|po\s*/?\s*loi\s*date"),
    ("document_type",    r"document\s*type"),
    ("start_date",       r"probable\s*start|start\s*date"),
    ("end_date",         r"probable\s*end|end\s*date"),
    ("owner",            r"bd\s*/?\s*kam|personnel"),
    ("sector",           r"^sector"),
    ("type_of_work",     r"type\s*of\s*work"),
    ("platform",         r"software\s*platform"),
    ("last_invoice_date", r"last\s*invoice\s*date"),
    ("invoice_no",       r"invoice\s*no"),
    # Order matters a lot in this block -- "Billed Value ... Excl" must be
    # tested before the looser "Amount ... Excl".
    ("order_value_ex",   r"^amount in rupees \(excl"),
    ("order_value_inc",  r"^amount in rupees \(incl"),
    ("billed_ex",        r"^billed value.*excl"),
    ("billed_inc",       r"^billed value.*incl"),
    ("collected_inc",    r"^collected amount.*incl"),
    ("to_bill_ex",       r"^amount to be billed.*exl|^amount to be billed.*excl"),
    ("to_bill_inc",      r"^amount to be billed.*incl"),
    ("receivable",       r"amount\s*receivable"),
    ("ar_priority",      r"ar\s*priority"),
    ("qty_ops",          r"quantity\s*by\s*ops"),
    ("qty_po",           r"quantities?\s*as\s*per\s*po"),
    ("qty_billed",       r"quantity\s*billed"),
    ("qty_balance",      r"balance\s*in\s*quantity"),
    ("invoice_status",   r"invoice\s*status"),
    ("billing_month",    r"actual\s*billing\s*month"),
    ("wo_status",        r"wo\s*status"),
    ("billing_status",   r"^billing\s*status"),
]


@dataclass
class BoardSchema:
    """The resolved role -> column-title mapping for one board."""

    board_key: str                       # "deals" or "work_orders"
    board_id: str
    board_name: str
    roles: dict[str, str] = field(default_factory=dict)      # role -> column title
    unmapped: list[str] = field(default_factory=list)        # titles we ignored

    def col(self, role: str) -> str | None:
        return self.roles.get(role)

    def has(self, *roles: str) -> bool:
        return all(r in self.roles for r in roles)

    def describe(self) -> str:
        lines = [f"Board '{self.board_name}' (id {self.board_id})"]
        for role, title in sorted(self.roles.items()):
            lines.append(f"  {role:22s} <- {title}")
        if self.unmapped:
            lines.append(f"  unmapped columns: {', '.join(self.unmapped)}")
        return "\n".join(lines)


def resolve_schema(board_key: str, board_id: str, board_name: str,
                   column_titles: list[str]) -> BoardSchema:
    """Match the board's real column titles onto semantic roles."""
    patterns = DEALS_ROLES if board_key == "deals" else WORK_ORDER_ROLES
    roles: dict[str, str] = {}
    used: set[str] = set()

    for role, pattern in patterns:
        rx = re.compile(pattern, re.I)
        for title in column_titles:
            if title in used or title.startswith("__"):
                continue
            if rx.search(str(title).strip()):
                roles[role] = title
                used.add(title)
                break

    unmapped = [t for t in column_titles
                if t not in used and not str(t).startswith("__")]
    return BoardSchema(board_key=board_key, board_id=board_id,
                       board_name=board_name, roles=roles, unmapped=unmapped)
