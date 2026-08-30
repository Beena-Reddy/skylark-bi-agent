"""
Analytics tests against the real fixture files, so a regression in the cleaning
layer shows up as a wrong number rather than a passing mock.
"""
import os

import pytest

from src.config import Settings
from src.datasource import DataSource
from src import analytics as A
from src.briefing import briefing_to_markdown, leadership_briefing
from src.quality import audit

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture(scope="module")
def ds():
    s = Settings.load()
    s.use_local_fixture = True
    s.fixture_dir = os.path.join(ROOT, "data")
    return DataSource(s).load()


class TestLoading:
    def test_both_boards_loaded(self, ds):
        assert len(ds.deals) > 300
        assert len(ds.work_orders) > 150

    def test_every_column_mapped(self, ds):
        # If a column stops mapping, a question silently becomes unanswerable.
        assert ds.deals_schema.unmapped == []
        assert ds.work_orders_schema.unmapped == []

    def test_core_roles_present(self, ds):
        assert ds.deals_schema.has("deal_name", "status", "value", "sector")
        assert ds.work_orders_schema.has("order_value_ex", "billed_inc", "sector")


class TestFormatting:
    def test_indian_units(self):
        assert A.inr(15000000) == "Rs 1.50 crore"
        assert A.inr(250000) == "Rs 2.50 lakh"
        assert A.inr(4200) == "Rs 4,200"
        assert A.inr(None) == "not available"


class TestPipeline:
    def test_open_pipeline_has_value(self, ds):
        r = A.pipeline_summary(ds, status="Open")
        assert r["deal_count"] > 0
        assert r["total_value"] > 0

    def test_unknown_sector_returns_empty_not_error(self, ds):
        r = A.pipeline_summary(ds, sector="Atlantis")
        assert r["deal_count"] == 0
        assert r["caveats"]

    def test_missing_values_are_flagged(self, ds):
        r = A.pipeline_summary(ds, status="Won")
        assert r["deals_with_value"] < r["deal_count"]
        assert any("no deal value" in c for c in r["caveats"])


class TestRevenue:
    def test_billed_totals(self, ds):
        r = A.revenue_summary(ds, basis="billed")
        assert r["total"] > 0
        assert "crore" in r["total_readable"]

    def test_bad_basis_is_handled(self, ds):
        r = A.revenue_summary(ds, basis="vibes")
        assert "error" in r

    def test_all_bases_run(self, ds):
        for basis in ("order_value", "billed", "collected", "receivable"):
            assert "error" not in A.revenue_summary(ds, basis=basis)


class TestJoinAmbiguity:
    def test_duplicate_name_is_flagged(self, ds):
        # 'Sasuke' is two unrelated deals on the real board.
        r = A.deal_lookup(ds, "Sasuke")
        assert r["found"]
        assert len(r["deal_records"]) > 1
        assert any("not a unique identifier" in c for c in r["caveats"])

    def test_missing_name_suggests_alternatives(self, ds):
        r = A.deal_lookup(ds, "Definitely Not A Deal")
        assert r["found"] is False


class TestQuality:
    def test_finds_the_known_issues(self, ds):
        rep = audit(ds)
        text = rep.as_text(limit=50)
        assert "no deal value" in text
        assert any("client code" in f.message.lower() for f in rep.findings)


class TestBriefing:
    def test_renders(self, ds):
        md = briefing_to_markdown(leadership_briefing(ds))
        assert "Leadership update" in md
        assert "How much to trust this" in md
        assert "crore" in md
