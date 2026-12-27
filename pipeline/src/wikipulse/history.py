"""Per-article history fetches for selected candidates."""

import logging
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import date, timedelta
from threading import local
from typing import Protocol

import duckdb

from wikipulse import db, quality
from wikipulse.candidates import Candidate
from wikipulse.client import WikimediaError
from wikipulse.config import Settings
from wikipulse.models import ArticleResponse

logger = logging.getLogger(__name__)

_BASELINE_DAYS = 28


class HistorySource(Protocol):
    """The fetch one candidate history needs."""

    def fetch_article_daily(
        self, article: str, start: date, end: date, force: bool = False
    ) -> ArticleResponse: ...


@dataclass
class HistorySummary:
    """Article history fetch results."""

    articles_considered: int = 0
    articles_fetched: int = 0
    rows: int = 0
    failures: list[str] = field(default_factory=list)


def has_baseline(
    connection: duckdb.DuckDBPyConnection,
    article: str,
    day: date,
    minimum_days: int = _BASELINE_DAYS,
) -> bool:
    """Return True when the 28 days before a spike are already stored."""
    row = connection.execute(
        """
        SELECT count(*), max(day)
        FROM article_daily
        WHERE article = ? AND day BETWEEN ? AND ?
        """,
        [article, day - timedelta(days=minimum_days + 7), day - timedelta(days=1)],
    ).fetchone()
    if row is None:
        return False
    count, latest = int(row[0]), row[1]
    return count >= minimum_days and latest is not None and latest >= day - timedelta(days=3)


def _fetch_one(
    client: HistorySource, article: str, start: date, end: date
) -> tuple[ArticleResponse | None, str | None]:
    try:
        response = client.fetch_article_daily(article, start, end)
        quality.validate_article_daily(response.items)
        return response, None
    except (WikimediaError, quality.DataQualityError) as exc:
        return None, f"{article}: {exc}"


def _targets(
    connection: duckdb.DuckDBPyConnection,
    unique: dict[str, date],
    lookback: int,
    *,
    force: bool,
) -> list[tuple[str, date, date]]:
    targets: list[tuple[str, date, date]] = []
    for article, day in sorted(unique.items()):
        start = day - timedelta(days=lookback)
        if not force and has_baseline(connection, article, day):
            current = connection.execute(
                "SELECT 1 FROM article_daily WHERE article = ? AND day = ?", [article, day]
            ).fetchone()
            if current is not None:
                continue
            start = day - timedelta(days=7)
        targets.append((article, start, day))
    return targets


def _record(
    connection: duckdb.DuckDBPyConnection,
    summary: HistorySummary,
    response: ArticleResponse | None,
    error: str | None,
) -> None:
    if response is not None:
        summary.rows += db.upsert_article_daily(connection, response.items)
        summary.articles_fetched += 1
    if error is not None:
        summary.failures.append(error)
        logger.warning("History failed for %s", error)


def fetch_candidate_history(
    settings: Settings,
    client: HistorySource,
    connection: duckdb.DuckDBPyConnection,
    candidates: Iterable[Candidate],
    *,
    lookback_days: int | None = None,
    force: bool = False,
    workers: int = 1,
    client_factory: Callable[[], HistorySource] | None = None,
) -> HistorySummary:
    """Fetch missing target-day observations and lookback for candidate articles."""
    if workers < 1:
        raise ValueError("workers must be at least 1")
    if workers > 1 and client_factory is None:
        raise ValueError("workers > 1 requires a client_factory")
    unique: dict[str, date] = {}
    for candidate in candidates:
        unique[candidate.article] = max(unique.get(candidate.article, candidate.day), candidate.day)
    summary = HistorySummary(articles_considered=len(unique))
    lookback = lookback_days or settings.candidate_history_days
    targets = _targets(connection, unique, lookback, force=force)

    if workers == 1:
        for index, (article, start, day) in enumerate(targets, start=1):
            response, error = _fetch_one(client, article, start, day)
            _record(connection, summary, response, error)
            if index % 10 == 0 or index == len(targets):
                logger.info(
                    "History %d/%d candidates; %d fetched, %d rows, %d failures",
                    index,
                    len(targets),
                    summary.articles_fetched,
                    summary.rows,
                    len(summary.failures),
                )
        return summary

    factory = client_factory
    if factory is None:
        raise ValueError("workers > 1 requires a client_factory")
    thread_state = local()

    def fetch_threaded(
        article: str, start: date, end: date
    ) -> tuple[ArticleResponse | None, str | None]:
        current = getattr(thread_state, "client", None)
        if current is None:
            current = factory()
            thread_state.client = current
        return _fetch_one(current, article, start, end)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {
            pool.submit(fetch_threaded, article, start, day): (article, day)
            for article, start, day in targets
        }
        for index, future in enumerate(as_completed(futures), start=1):
            response, error = future.result()
            _record(connection, summary, response, error)
            if index % 50 == 0 or index == len(targets):
                logger.info(
                    "History %d/%d candidates; %d fetched, %d rows, %d failures",
                    index,
                    len(targets),
                    summary.articles_fetched,
                    summary.rows,
                    len(summary.failures),
                )
    return summary
