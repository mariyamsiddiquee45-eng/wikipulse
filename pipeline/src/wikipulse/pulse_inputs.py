"""Maintain a rolling watch pool independently of the articles that already spiked."""

import json
import logging
from datetime import date, timedelta
from pathlib import Path

import duckdb
import pandas as pd

from wikipulse import pulse_signals
from wikipulse.client import ApiError, NotFoundError, WikimediaClient, WikimediaError
from wikipulse.config import Settings
from wikipulse.filters import is_article_title, normalize_title
from wikipulse.models import TopArticle
from wikipulse.quality import validate_article_daily, validate_top

logger = logging.getLogger(__name__)
# Two years of targets, a prior season for their features and room for evaluation.
LOOKBACK = 3 * 365 + 90


def open_counts(settings: Settings) -> duckdb.DuckDBPyConnection:
    """Store the English counts once; issue files never replace the observations."""
    path = settings.data_dir / "pulse"
    path.mkdir(exist_ok=True, parents=True)
    db = duckdb.connect(str(path / "attention.duckdb"), config={"threads": 2})
    db.execute("""CREATE TABLE IF NOT EXISTS counts(
        article VARCHAR NOT NULL, day DATE NOT NULL, views BIGINT NOT NULL CHECK(views>=0),
        PRIMARY KEY(article,day))""")
    db.execute("""CREATE TABLE IF NOT EXISTS requested_history(
        article VARCHAR PRIMARY KEY, first_day DATE NOT NULL)""")
    seed = settings.data_dir / "lab/forward.parquet"
    if seed.exists() and not db.execute("SELECT 1 FROM counts LIMIT 1").fetchone():
        db.execute("INSERT INTO counts SELECT article,day,views FROM read_parquet(?)", [str(seed)])
    return db


def _roster(data: Path) -> list[str]:
    path = data / "lab/forward-cohort.json"
    return [name for name, _ in json.loads(path.read_text())] if path.exists() else []


def replay_titles(settings: Settings, cutoff: date) -> tuple[list[str], date]:
    """Prevent a replay from borrowing a watchlist chosen after the forecast date."""
    path = settings.data_dir / "lab/forward.json"
    roster = _roster(settings.data_dir)
    if not roster or not path.exists():
        raise ValueError("Replay requires the frozen forward cohort and forward.parquet")
    metadata = json.loads(path.read_text())
    selected = date.fromisoformat(metadata["selection_through"])
    if not selected <= cutoff <= date.fromisoformat(metadata["last"]):
        raise ValueError("Choose a cutoff within the frozen cohort's observation window")
    return roster, selected


class InvalidRanking(ValueError):
    """The upstream response is not a complete ranking for the requested date."""


def ranking(settings: Settings, client: WikimediaClient, day: date) -> list[TopArticle]:
    """Retry a cached invalid HTTP 200 on the next scheduled check."""
    pending = settings.data_dir / "pending-ranking"
    try:
        top = client.fetch_top(day, force=pending.exists())
        item = top.items[0]
        if (
            len(top.items) != 1
            or item.date != day
            or item.project != "en.wikipedia"
            or item.access != "all-access"
            or not item.articles
        ):
            raise ValueError(f"No valid ranking for {day}")
        validate_top(item.articles)
    except NotFoundError:
        raise
    except (WikimediaError, ValueError) as exc:
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        pending.touch()
        if isinstance(exc, ValueError):
            raise InvalidRanking(f"No valid ranking for {day}") from exc
        raise
    pending.unlink(missing_ok=True)
    return item.articles


def watchlist(settings: Settings, client: WikimediaClient, cutoff: date) -> list[str]:
    """Retain out-of-ranking candidates, while reserving room for fresh stories each day."""
    entries = ranking(settings, client, cutoff)
    ranked = [r.article for r in entries if is_article_title(r.article, settings.denylist_items)]
    pinned = settings.data_dir / "pulse/watch.txt"
    pool = []
    if pinned.exists():
        pool = [normalize_title(line) for line in pinned.read_text().splitlines() if line.strip()]
    signals = settings.data_dir / "pulse/signals"
    pulse_signals.capture(signals, client, cutoff)
    snapshot = pulse_signals.history(signals, cutoff, 0).get(cutoff)
    if snapshot:
        pool.extend(pulse_signals.candidates(snapshot.by_title))
    pool.extend(_roster(settings.data_dir))
    if settings.db_path.exists():
        with duckdb.connect(str(settings.db_path), read_only=True) as archive:
            older = archive.execute(
                """SELECT article FROM top_daily WHERE day >= ? AND day < ?
                   GROUP BY article ORDER BY max(day) DESC, min(rank), article LIMIT 500""",
                [cutoff - timedelta(days=28), cutoff],
            ).fetchall()
            pool.extend(row[0] for row in older)
    pool = [name for name in pool if is_article_title(name, settings.denylist_items)]
    return list(dict.fromkeys([*ranked[:40], *pool, *ranked[40:]]))[:240]


def refresh(
    db: duckdb.DuckDBPyConnection,
    client: WikimediaClient,
    titles: list[str],
    cutoff: date,
    pending: dict[str, date],
) -> None:
    """Backfill from the latest count, including due results for pages that left the pool."""
    span = {
        article: (first, last)
        for article, first, last in db.execute(
            """SELECT article, least(min(day), min(first_day)), max(day)
               FROM counts LEFT JOIN requested_history USING(article)
               WHERE day<=? GROUP BY 1""",
            [cutoff],
        ).fetchall()
    }
    start = cutoff - timedelta(days=LOOKBACK)
    requests = {
        name: span[name][1] + timedelta(days=1)
        if name in span and span[name][0] <= start
        else start
        for name in titles
    }
    for name, day in pending.items():
        # A scoring-only run must not strand a gap before the first due target.
        if name in span:
            day = min(day, max(start, span[name][1] + timedelta(days=1)))
        requests[name] = min(requests.get(name, day), day)
    for name, first in requests.items():
        if first > cutoff:
            continue
        try:
            rows = client.fetch_article_daily(
                name, first, cutoff, force=name in pending or first == cutoff
            )
        except ApiError as exc:
            if exc.status in (403, 429):
                raise
            logger.warning("Skipping unavailable history for %s: %s", name, exc.status)
            continue
        validate_article_daily(rows.items)
        observed = [r for r in rows.items if first <= r.date <= cutoff]
        if not observed:
            continue
        # Persist each response before the next network request. A rate limit or a
        # restart should not lose a partially completed collection.
        db.execute(
            "INSERT OR IGNORE INTO counts SELECT ?, unnest(?::DATE[]), unnest(?::BIGINT[])",
            [name, [r.date for r in observed], [r.views for r in observed]],
        )
        if first <= start:
            # A newer article cannot have observations before it was created.
            db.execute(
                """INSERT INTO requested_history VALUES (?,?) ON CONFLICT (article)
                   DO UPDATE SET first_day =
                      least(requested_history.first_day, excluded.first_day)""",
                [name, first],
            )


def histories(db: duckdb.DuckDBPyConnection, titles: list[str], cutoff: date) -> pd.DataFrame:
    """A hard boundary between inputs to the models and outcomes available for scoring."""
    return db.execute(
        """SELECT article,day,views FROM counts
           WHERE article IN (SELECT unnest(?)) AND day BETWEEN ? AND ? ORDER BY article,day""",
        [titles, cutoff - timedelta(days=LOOKBACK), cutoff],
    ).fetchdf(date_as_object=True)


def archive_context(settings: Settings, cutoff: date, titles: list[str]) -> pd.DataFrame:
    """Include current spike stories for browsing without altering the forecast sample."""
    if not settings.db_path.exists():
        return pd.DataFrame(columns=["article", "day", "views"])
    with duckdb.connect(str(settings.db_path), read_only=True) as archive:
        return archive.execute(
            """WITH extra AS (SELECT article FROM spikes WHERE day=?
                  AND article NOT IN (SELECT unnest(?)) ORDER BY score DESC, article LIMIT 30)
               SELECT article,day,views FROM article_daily JOIN extra USING(article)
               WHERE day BETWEEN ? AND ? ORDER BY article,day""",
            [cutoff, titles, cutoff - timedelta(days=364), cutoff],
        ).fetchdf(date_as_object=True)
