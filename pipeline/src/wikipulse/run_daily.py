"""End-to-end incremental daily pipeline."""

import logging
from dataclasses import dataclass, field
from datetime import timedelta

from wikipulse import db
from wikipulse.candidates import select_candidates
from wikipulse.classifier import classifier_ready, classify_spikes
from wikipulse.client import WikimediaClient
from wikipulse.config import Settings
from wikipulse.events import cluster_range
from wikipulse.export import ExportSummary, export_all
from wikipulse.features import detect_range
from wikipulse.history import fetch_candidate_history
from wikipulse.ingest import backfill, last_complete_day
from wikipulse.summaries import ensure_summaries

logger = logging.getLogger(__name__)


@dataclass
class DailySummary:
    """Counts from one daily run."""

    data_through: str
    ingested_days: int = 0
    candidates: int = 0
    spikes: int = 0
    events: int = 0
    articles: int = 0
    export: ExportSummary | None = None
    warnings: list[str] = field(default_factory=list)
    failures: list[str] = field(default_factory=list)


def run_daily(
    settings: Settings,
    *,
    client: WikimediaClient | None = None,
    ingest_days: int = 7,
    window_days: int = 3,
    defer_export: bool = False,
) -> DailySummary:
    """Ingest, detect, score, cluster and export; non-blocking source failures become warnings."""
    if not 1 <= window_days <= ingest_days:
        raise ValueError("Require 1 <= window days <= ingest days")
    source = client or WikimediaClient(settings)
    connection = db.connect(settings)
    run_id = db.start_run(connection, "run-daily")
    end = last_complete_day()
    window_start = end - timedelta(days=window_days - 1)
    summary = DailySummary(data_through=end.isoformat())
    try:
        ingest = backfill(
            settings,
            source,
            connection,
            end - timedelta(days=ingest_days - 1),
            end,
            require_edits=False,
        )
        summary.ingested_days = ingest.days_ingested
        summary.warnings.extend(ingest.failures)

        candidates = []
        current = window_start
        while current <= end:
            candidates.extend(select_candidates(connection, current, settings))
            current += timedelta(days=1)
        summary.candidates = len(candidates)
        history = fetch_candidate_history(settings, source, connection, candidates)
        summary.warnings.extend(history.failures)

        features, inserted = detect_range(connection, settings, window_start, end)
        summary.spikes = inserted
        if settings.apply_classifier:
            if classifier_ready(settings):
                classify_spikes(connection, settings, window_start, end)
            else:
                summary.warnings.append("No classifier qualified for daily scoring.")

        spike_articles = [
            str(row[0])
            for row in connection.execute(
                "SELECT DISTINCT article FROM spikes WHERE day BETWEEN ? AND ?",
                [window_start, end],
            ).fetchall()
        ]
        _, summary_failures = ensure_summaries(connection, source, spike_articles)
        if summary_failures:
            summary.warnings.append(f"{summary_failures} article summaries are unavailable.")
        events = cluster_range(connection, window_start, end)
        summary.events = len(events)
        summary.articles = len(spike_articles)

        available = connection.execute("SELECT count(*) FROM days WHERE top_ok").fetchone()
        if available is None or int(available[0]) == 0:
            raise RuntimeError("No complete pageview days are available to export")

        db.finish_run(
            connection,
            run_id,
            ok=True,
            counts={
                "days": summary.ingested_days,
                "candidates": summary.candidates,
                "features": len(features),
                "spikes": summary.spikes,
                "events": summary.events,
            },
            failures=summary.warnings,
        )
        if not defer_export:
            summary.export = export_all(settings, connection)
            if summary.export.data_through is not None:
                summary.data_through = summary.export.data_through.isoformat()
        return summary
    except Exception as exc:
        db.finish_run(
            connection,
            run_id,
            ok=False,
            counts={},
            failures=[*summary.warnings, *summary.failures, str(exc)],
        )
        logger.exception("Daily run failed")
        raise
    finally:
        connection.close()
