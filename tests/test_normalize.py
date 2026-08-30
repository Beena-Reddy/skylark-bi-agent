"""Unit tests for the cleaning layer. These run without network access."""
import pandas as pd
import pytest

from src.normalize import (
    canonical_label, canonical_sector, normalize_board, parse_date,
    parse_money, parse_month, parse_quantity, parse_stage,
)
from src.schema import resolve_schema


class TestDates:
    @pytest.mark.parametrize("raw,expected", [
        ("2025-09-27", "2025-09-27"),
        ("27/09/2025", "2025-09-27"),      # dayfirst, Indian convention
        ("27-Sep-2025", "2025-09-27"),
        ("Sep 27, 2025", "2025-09-27"),
        ("2025-09-27 00:00:00", "2025-09-27"),
    ])
    def test_formats(self, raw, expected):
        assert str(parse_date(raw).date()) == expected

    def test_excel_serial(self):
        assert str(parse_date("45927").date()) == "2025-09-27"

    @pytest.mark.parametrize("raw", ["", "  ", "N/A", "TBD", "-", None, "banana"])
    def test_nulls_and_garbage(self, raw):
        assert parse_date(raw) is None


class TestMoney:
    @pytest.mark.parametrize("raw,expected", [
        (264398.08, 264398.08),
        ("264398.08", 264398.08),
        ("Rs 2,64,398", 264398.0),
        ("₹1,000", 1000.0),
        ("12 lakh", 1200000.0),
        ("1.4 cr", 14000000.0),
        ("(5000)", -5000.0),           # accounting negative
    ])
    def test_parses(self, raw, expected):
        assert parse_money(raw) == pytest.approx(expected)

    @pytest.mark.parametrize("raw", ["", "N/A", "pending", None])
    def test_nulls(self, raw):
        assert parse_money(raw) is None


class TestMonths:
    @pytest.mark.parametrize("raw,expected", [
        ("Dec", 12), ("December", 12), ("dec", 12), ("June", 6),
        ("6", 6), ("Sept", 9),
    ])
    def test_variants(self, raw, expected):
        assert parse_month(raw) == expected

    def test_invalid(self):
        assert parse_month("Smarch") is None


class TestQuantity:
    def test_with_unit(self):
        assert parse_quantity("5360 HA") == (5360.0, "HA")

    def test_bare_number(self):
        assert parse_quantity("4") == (4.0, None)

    def test_decimal(self):
        assert parse_quantity("1178.88") == (1178.88, None)

    def test_unparseable(self):
        assert parse_quantity("as per site") == (None, None)


class TestLabels:
    def test_casing_drift_collapses(self):
        # The real board contains 'BIlled' alongside 'Billed'.
        assert canonical_label("BIlled") == canonical_label("Billed") == "Billed"

    def test_sector_aliases(self):
        assert canonical_sector("renewable") == "Renewables"
        assert canonical_sector("RAILWAY") == "Railways"

    def test_tender_is_not_a_sector(self):
        assert canonical_sector("Tender") is None

    def test_stage_letter_split(self):
        assert parse_stage("E. Proposal/Commercials Sent") == (
            "E", "Proposal/Commercials Sent")

    def test_stage_without_letter(self):
        assert parse_stage("Project Completed") == (None, "Project Completed")


class TestNormalizeBoard:
    def _schema(self, rows):
        return resolve_schema("deals", "1", "Deals", list(rows[0].keys()))

    def test_drops_embedded_header_rows(self):
        rows = [
            {"Deal Name": "Naruto", "Deal Status": "Open", "Deal Stage": "A. Lead Generated"},
            # This is the junk row shape found twice in the real export.
            {"Deal Name": "Nezuko", "Deal Status": "Deal Status", "Deal Stage": "Deal Stage"},
            {"Deal Name": "Sakura", "Deal Status": "Won", "Deal Stage": "G. Project Won"},
        ]
        res = normalize_board(rows, self._schema(rows))
        assert len(res.df) == 2
        assert res.dropped_rows == 1
        assert any("header text" in n for n in res.notes)

    def test_keeps_rows_with_unparseable_values(self):
        rows = [
            {"Deal Name": "A", "Masked Deal value": "1000", "Created Date": "2025-01-01"},
            {"Deal Name": "B", "Masked Deal value": "unknown", "Created Date": "not a date"},
        ]
        res = normalize_board(rows, resolve_schema("deals", "1", "D", list(rows[0].keys())))
        assert len(res.df) == 2               # nothing silently dropped
        assert pd.isna(res.df.loc[1, "value"])
        assert res.notes                       # and it told us

    def test_deal_key_is_case_insensitive(self):
        rows = [{"Deal Name": "Sasuke"}, {"Deal Name": "  sasuke "}]
        res = normalize_board(rows, resolve_schema("deals", "1", "D", ["Deal Name"]))
        assert res.df["deal_key"].nunique() == 1

    def test_empty_board(self):
        res = normalize_board([], resolve_schema("deals", "1", "D", []))
        assert res.df.empty
        assert res.notes
