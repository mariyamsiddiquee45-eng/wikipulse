"""Fetch attributed Wikipedia extracts for spike articles."""

import logging
from collections.abc import Iterable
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


def ensure_summaries(
    connection: duckdb.DuckDBPyConnection,
    client: SummarySource,
    articles: Iterable[str],
    force: bool = False,
) -> tuple[int, int]:
    """Fetch and store missing article summaries; returns (fetched, failed)."""
    fetched = 0
    failed = 0
    for article in sorted(set(articles)):
        exists = connection.execute(
            "SELECT 1 FROM article_meta WHERE article = ?", [article]
        ).fetchone()
        if exists is not None and not force:
            continue
        try:
            summary = client.fetch_summary(article, force=force)
        except NotFoundError:
            logger.info("No summary for %s", article)
            failed += 1
            continue
        except (WikimediaError, ValidationError) as exc:
            logger.warning("Summary failed for %s: %s", article, exc)
            failed += 1
            continue
        db.upsert_meta(connection, article, summary)
        fetched += 1
    return fetched, failed

