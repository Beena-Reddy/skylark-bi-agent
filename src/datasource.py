"""
The single place the rest of the app gets data from.

Fetches both boards from monday.com, resolves their schemas, normalises them,
and caches the result for a short TTL so that a five-question conversation does
not hit the API twenty times. The cache is what keeps us comfortably inside the
free-tier rate limits on both monday.com and the LLM provider.
"""
from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass, field
from typing import Any

import pandas as pd

from .config import Settings, settings as default_settings
from .monday_client import MondayClient, MondayError, RawBoard
from .normalize import CleanResult, normalize_board
from .schema import BoardSchema, resolve_schema

log = logging.getLogger(__name__)


@dataclass
class Dataset:
    """Both boards, cleaned, plus everything needed to explain them."""

    deals: pd.DataFrame
    work_orders: pd.DataFrame
    deals_schema: BoardSchema
    work_orders_schema: BoardSchema
    notes: list[str] = field(default_factory=list)
    fetched_at: float = 0.0
    source: str = "monday.com"

    @property
    def age_seconds(self) -> float:
        return time.time() - self.fetched_at


def _fixture_board(board_key: str, fixture_dir: str) -> RawBoard:
    """
    Load a board from the CSV fixtures in data/.

    This path exists so the cleaning and analytics layers can be unit-tested
    without network access, and so a developer can work on the UI offline. The
    deployed app never uses it: USE_LOCAL_FIXTURE defaults to 0 and is not set
    in the Streamlit secrets template.
    """
    filename = ("IMPORT_Deals.csv" if board_key == "deals"
                else "IMPORT_Work_Orders.csv")
    path = os.path.join(fixture_dir, filename)
    df = pd.read_csv(path, dtype=str, keep_default_na=False)
    columns = [{"id": c, "title": c, "type": "text"} for c in df.columns]
    rows = df.to_dict(orient="records")
    return RawBoard(board_id=f"fixture:{board_key}",
                    name=f"{board_key} (local fixture)",
                    columns=columns, rows=rows)


class DataSource:
    def __init__(self, settings: Settings | None = None):
        self.settings = settings or default_settings
        self._cache: Dataset | None = None
        self._client: MondayClient | None = None

    @property
    def client(self) -> MondayClient:
        if self._client is None:
            self._client = MondayClient(self.settings)
        return self._client

    def _raw(self, board_key: str) -> RawBoard:
        if self.settings.use_local_fixture:
            return _fixture_board(board_key, self.settings.fixture_dir)
        board_id = (self.settings.board_deals if board_key == "deals"
                    else self.settings.board_work_orders)
        return self.client.fetch_board(board_id)

    def load(self, force: bool = False) -> Dataset:
        if (not force and self._cache is not None
                and self._cache.age_seconds < self.settings.cache_ttl_seconds):
            return self._cache

        notes: list[str] = []

        raw_deals = self._raw("deals")
        deals_schema = resolve_schema("deals", raw_deals.board_id,
                                      raw_deals.name, raw_deals.column_titles)
        deals_clean: CleanResult = normalize_board(raw_deals.rows, deals_schema)

        raw_wo = self._raw("work_orders")
        wo_schema = resolve_schema("work_orders", raw_wo.board_id,
                                   raw_wo.name, raw_wo.column_titles)
        wo_clean: CleanResult = normalize_board(raw_wo.rows, wo_schema)

        for prefix, res, sch in (("Deals", deals_clean, deals_schema),
                                 ("Work Orders", wo_clean, wo_schema)):
            for n in res.notes:
                notes.append(f"{prefix}: {n}")
            missing_core = [r for r in ("deal_name", "sector")
                            if not sch.has(r)]
            if missing_core:
                notes.append(
                    f"{prefix}: could not find a column for "
                    f"{', '.join(missing_core)}. Some questions will not be "
                    f"answerable until that column exists on the board."
                )

        self._cache = Dataset(
            deals=deals_clean.df,
            work_orders=wo_clean.df,
            deals_schema=deals_schema,
            work_orders_schema=wo_schema,
            notes=notes,
            fetched_at=time.time(),
            source=("local fixture" if self.settings.use_local_fixture
                    else "monday.com"),
        )
        log.info("Loaded %s deals and %s work orders from %s",
                 len(self._cache.deals), len(self._cache.work_orders),
                 self._cache.source)
        return self._cache

    def health(self) -> dict[str, Any]:
        """Used by the sidebar connection indicator."""
        if self.settings.use_local_fixture:
            return {"ok": True, "who": "local fixture mode", "source": "fixture"}
        try:
            me = self.client.whoami()
            return {"ok": True, "who": me.get("name", "unknown"),
                    "source": "monday.com"}
        except MondayError as exc:
            return {"ok": False, "error": str(exc), "source": "monday.com"}

    def invalidate(self) -> None:
        self._cache = None
