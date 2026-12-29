"""Find Trends keeps Manual / Suggestions; the daily schedule clears them."""
from __future__ import annotations

from unittest.mock import patch

from app.trends.scheduler import run_daily_agent0_job


def _ingest_result():
    return {"items": [{"title": "Story"}], "meta": {"raw_count": 1, "mode": "test"}}


def test_find_trends_does_not_clear_manual_briefs():
    with (
        patch("app.trends.pipeline.fetch_daily_raw_ingest", return_value=_ingest_result()),
        patch("app.trends.research_ui.clear_raw_feed_cache"),
        patch("app.trends.store.clear_manual_briefs_from_board") as clear_manual,
    ):
        run_daily_agent0_job(clear_manual=False)
    clear_manual.assert_not_called()


def test_daily_schedule_clears_manual_briefs():
    with (
        patch("app.trends.pipeline.fetch_daily_raw_ingest", return_value=_ingest_result()),
        patch("app.trends.research_ui.clear_raw_feed_cache"),
        patch("app.trends.store.clear_manual_briefs_from_board") as clear_manual,
    ):
        run_daily_agent0_job()
    clear_manual.assert_called_once()
