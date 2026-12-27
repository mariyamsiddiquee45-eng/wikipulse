"""Fetch attributed Wikipedia extracts for spike articles."""

import logging
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor, as_completed
from threading import local
from typing import Protocol

import duckdb
from pydantic import ValidationError

from wikipulse import db
from wikipulse.client import NotFoundError, WikimediaError
from wikipulse.models import Summary

logger = logging.getLogger(__name__)


class SummarySource(Protocol):
    """The one client call summary ingestion needs."""

    def fetch_summary(self, article: str, force: bool = False) -> Summary: ...


def _fetch(
    client: SummarySource, article: str, force: bool
) -> tuple[Summary | None, bool, str | None]:
    try:
        return client.fetch_summary(article, force=force), False, None
    except NotFoundError:
        return None, True, None
    except (WikimediaError, ValidationError) as exc:
        return None, False, str(exc)


def _record(
    connection: duckdb.DuckDBPyConnection,
    article: str,
    summary: Summary | None,
    missing: bool,
    error: str | None,
) -> tuple[int, int]:
    if summary is not None:
        db.upsert_meta(connection, article, summary)
        return 1, 0
    if missing:
        logger.info("No summary for %s", article)
    elif error is not None:
        logger.warning("Summary failed for %s: %s", article, error)
    return 0, 1


def ensure_summaries(
    connection: duckdb.DuckDBPyConnection,
    client: SummarySource,
    articles: Iterable[str],
    force: bool = False,
    *,
    workers: int = 1,
    client_factory: Callable[[], SummarySource] | None = None,
) -> tuple[int, int]:
    """Fetch and store missing article summaries; returns (fetched, failed)."""
    if workers < 1:
        raise ValueError("workers must be at least 1")
    if workers > 1 and client_factory is None:
        raise ValueError("workers > 1 requires a client_factory")
    pending = []
    for article in sorted(set(articles)):
        exists = connection.execute(
            "SELECT 1 FROM article_meta WHERE article = ?", [article]
        ).fetchone()
        if exists is not None and not force:
            continue
        pending.append(article)

    fetched = 0
    failed = 0
    if workers == 1:
        for index, article in enumerate(pending, start=1):
            summary, missing, error = _fetch(client, article, force)
            added, lost = _record(connection, article, summary, missing, error)
            fetched += added
            failed += lost
            if index % 50 == 0 or index == len(pending):
                logger.info(
                    "Summaries %d/%d; %d fetched, %d failed", index, len(pending), fetched, failed
                )
        return fetched, failed

    factory = client_factory
    if factory is None:
        raise ValueError("workers > 1 requires a client_factory")
    thread_state = local()

    def fetch_threaded(article: str) -> tuple[Summary | None, bool, str | None]:
        current = getattr(thread_state, "client", None)
        if current is None:
            current = factory()
            thread_state.client = current
        return _fetch(current, article, force)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(fetch_threaded, article): article for article in pending}
        for index, future in enumerate(as_completed(futures), start=1):
            article = futures[future]
            summary, missing, error = future.result()
            added, lost = _record(connection, article, summary, missing, error)
            fetched += added
            failed += lost
            if index % 50 == 0 or index == len(pending):
                logger.info(
                    "Summaries %d/%d; %d fetched, %d failed", index, len(pending), fetched, failed
                )
    return fetched, failed
