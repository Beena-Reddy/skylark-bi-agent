"""
monday.com API v2 client.

Design notes
------------
* Board *structure* is discovered at runtime. We ask monday.com for the column
  list and build the dataframe from whatever comes back, so renaming a column
  on the board does not break the agent -- it just changes a header.
* items_page is cursor-paginated. monday.com caps a page at 500 items; we loop
  until the cursor comes back null.
* monday.com bills queries against a "complexity budget" rather than a plain
  request count, so a 429 is a normal operating condition, not a bug. We back
  off exponentially and surface a readable message if we still can't get through.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Any

import httpx

from .config import Settings

log = logging.getLogger(__name__)

API_URL = "https://api.monday.com/v2"
API_VERSION = "2024-10"
PAGE_SIZE = 100

BOARD_QUERY = """
query ($boardId: [ID!], $cursor: String, $limit: Int!) {
  boards (ids: $boardId) {
    id
    name
    columns { id title type }
    items_page (limit: $limit, cursor: $cursor) {
      cursor
      items {
        id
        name
        column_values { id text type }
      }
    }
  }
}
"""

BOARD_LIST_QUERY = """
query { boards (limit: 50) { id name items_count } }
"""


class MondayError(RuntimeError):
    """Anything that stops us getting data out of monday.com."""


@dataclass
class RawBoard:
    """A board exactly as monday.com gave it to us. No cleaning applied yet."""

    board_id: str
    name: str
    columns: list[dict[str, str]]           # [{id, title, type}]
    rows: list[dict[str, Any]]              # [{column title -> text}]

    @property
    def column_titles(self) -> list[str]:
        return [c["title"] for c in self.columns]


class MondayClient:
    def __init__(self, settings: Settings):
        self.settings = settings
        self._client = httpx.Client(
            timeout=settings.request_timeout,
            headers={
                "Authorization": settings.monday_token,
                "Content-Type": "application/json",
                "API-Version": API_VERSION,
            },
        )

    # ---------------------------------------------------------------- transport
    def _post(self, query: str, variables: dict | None = None,
              attempt: int = 0) -> dict:
        max_attempts = 4
        try:
            resp = self._client.post(
                API_URL, json={"query": query, "variables": variables or {}}
            )
        except httpx.RequestError as exc:
            if attempt + 1 < max_attempts:
                time.sleep(2 ** attempt)
                return self._post(query, variables, attempt + 1)
            raise MondayError(
                "Could not reach monday.com. Check your network connection and "
                f"try again. ({exc.__class__.__name__})"
            ) from exc

        # 429 = rate/complexity budget. 5xx = their side. Both are worth retrying.
        if resp.status_code in (429, 500, 502, 503, 504):
            if attempt + 1 < max_attempts:
                wait = float(resp.headers.get("Retry-After", 2 ** attempt))
                log.warning("monday.com returned %s, retrying in %ss",
                            resp.status_code, wait)
                time.sleep(min(wait, 15))
                return self._post(query, variables, attempt + 1)
            raise MondayError(
                "monday.com is rate-limiting this account. Wait about a minute "
                "and ask again -- the data is fine, we are just querying too fast."
            )

        if resp.status_code == 401:
            raise MondayError(
                "monday.com rejected the API token. Regenerate it under "
                "avatar menu > Developers > My Access Tokens and update your secrets."
            )
        if resp.status_code >= 400:
            raise MondayError(
                f"monday.com returned HTTP {resp.status_code}. "
                f"Response: {resp.text[:300]}"
            )

        payload = resp.json()

        # GraphQL reports errors in a 200 response, so status code alone is not enough.
        if "errors" in payload and payload["errors"]:
            messages = "; ".join(
                e.get("message", str(e)) for e in payload["errors"]
            )
            if "complexity" in messages.lower() and attempt + 1 < max_attempts:
                time.sleep(2 ** attempt + 1)
                return self._post(query, variables, attempt + 1)
            raise MondayError(f"monday.com query failed: {messages}")

        if "data" not in payload:
            raise MondayError(f"Unexpected response from monday.com: {payload}")
        return payload["data"]

    # ---------------------------------------------------------------- public API
    def whoami(self) -> dict:
        """Cheap call used by the connection health check in the sidebar."""
        data = self._post("query { me { name email } }")
        return data.get("me", {})

    def list_boards(self) -> list[dict]:
        """Handy for setup: prints every board id the token can see."""
        return self._post(BOARD_LIST_QUERY).get("boards", [])

    def fetch_board(self, board_id: str) -> RawBoard:
        """Pull every item on a board, following the cursor to the last page."""
        if not board_id:
            raise MondayError("No board id was configured for this board.")

        cursor: str | None = None
        rows: list[dict[str, Any]] = []
        columns: list[dict[str, str]] = []
        board_name = ""
        pages = 0

        while True:
            data = self._post(
                BOARD_QUERY,
                {"boardId": [str(board_id)], "cursor": cursor, "limit": PAGE_SIZE},
            )
            boards = data.get("boards") or []
            if not boards:
                raise MondayError(
                    f"Board {board_id} was not found, or this token cannot see it. "
                    "Check the id in your board URL and confirm the token belongs "
                    "to the same monday.com account."
                )

            board = boards[0]
            if not columns:
                columns = board.get("columns", [])
                board_name = board.get("name", "")

            title_by_id = {c["id"]: c["title"] for c in columns}
            page = board.get("items_page") or {}

            for item in page.get("items", []):
                # `name` is monday.com's own item title column, which the CSV
                # import fills from the first spreadsheet column.
                row: dict[str, Any] = {"__item_id": item.get("id"),
                                       "__item_name": item.get("name")}
                for cv in item.get("column_values", []):
                    title = title_by_id.get(cv["id"], cv["id"])
                    row[title] = cv.get("text")
                rows.append(row)

            cursor = page.get("cursor")
            pages += 1
            if not cursor:
                break
            if pages > 60:  # ~6000 rows; a guard against an infinite cursor loop
                log.warning("Stopped paginating board %s after %s pages", board_id, pages)
                break

        log.info("Fetched board %s (%s): %s rows over %s page(s)",
                 board_id, board_name, len(rows), pages)
        return RawBoard(board_id=str(board_id), name=board_name,
                        columns=columns, rows=rows)

    def close(self) -> None:
        self._client.close()
