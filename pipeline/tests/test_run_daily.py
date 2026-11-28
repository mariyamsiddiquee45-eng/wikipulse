from datetime import date
from pathlib import Path
from typing import cast

import duckdb
import pytest

from wikipulse import db
from wikipulse.client import ApiError, WikimediaClient
from wikipulse.config import Settings
from wikipulse.export import ExportSummary
from wikipulse.ingest import last_complete_day
from wikipulse.models import ArticleResponse, EditedResponse, Summary, TopArticle, TopResponse
from wikipulse.run_daily import run_daily


class FailingSource:
    """Every source call fails, as during a Wikimedia outage or a late publication."""

    def fetch_top(self, day: date, force: bool = False) -> TopResponse:
        raise ApiError(503, "test", f"top failed for {day}")

    def fetch_edited(self, day: date, force: bool = False) -> EditedResponse:
        raise ApiError(503, "test", f"edits failed for {day}")

    def fetch_article_daily(
        self, article: str, start: date, end: date, force: bool = False
    ) -> ArticleResponse:
        raise ApiError(503, "test", f"history failed for {article}")

    def fetch_summary(self, article: str, force: bool = False) -> Summary:
        raise ApiError(503, "test", f"summary failed for {article}")


def test_partial_source_failures_still_publish(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    day = last_complete_day()
    connection = db.connect(settings)
    db.upsert_top(connection, day, [TopArticle(article="Alpha", views=1000, rank=1)])
    db.mark_day(connection, day, top_ok=True, edits_ok=False)
    connection.close()

    published: list[Path] = []

    def fake_export(active: Settings, _: duckdb.DuckDBPyConnection) -> ExportSummary:
        published.append(active.export_dir)
        return ExportSummary(output_dir=active.export_dir, data_through=day, days=1)

    monkeypatch.setattr("wikipulse.run_daily.export_all", fake_export)
    summary = run_daily(
        settings,
        client=cast(WikimediaClient, FailingSource()),
        ingest_days=2,
        window_days=2,
    )

    assert summary.export is not None
    assert published == [settings.export_dir]
    assert summary.failures == []
    assert summary.warnings

    connection = db.connect(settings)
    row = connection.execute(
        "SELECT ok FROM runs WHERE kind = 'run-daily' ORDER BY started_at DESC LIMIT 1"
    ).fetchone()
    connection.close()
    assert row == (True,)
