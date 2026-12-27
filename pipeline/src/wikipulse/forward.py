"""Freeze a user-only Wikipedia sample before fetching any later outcomes."""

import hashlib
import json
import logging
from datetime import date
from pathlib import Path

import duckdb
import pandas as pd

from wikipulse.client import WikimediaClient
from wikipulse.config import Settings

START = date(2024, 12, 12)
CUTOFF = date(2026, 11, 27)
END = date(2026, 12, 11)


def cohort(db: duckdb.DuckDBPyConnection, per_group: int = 80) -> list[tuple[str, str]]:
    """Stratify on past appearances only. Never drop a page for missing test traffic."""
    return db.execute(
        """
        WITH previously_observed AS (
          SELECT article, count(*) AS n, median(views) AS typical
          FROM article_daily WHERE day <= ? GROUP BY article HAVING n>=70
        ), eligible AS (
          SELECT article, CASE WHEN article NOT IN (SELECT article FROM spikes WHERE day<=?)
          THEN 'no recorded spike' WHEN typical < 1500 THEN 'smaller movers'
          ELSE 'larger movers' END AS stratum FROM previously_observed
        )
        SELECT article, stratum FROM eligible
        QUALIFY row_number() OVER(PARTITION BY stratum ORDER BY md5(article))<=?
        ORDER BY md5(article)
    """,
        [CUTOFF, CUTOFF, per_group],
    ).fetchall()


def collect(settings: Settings) -> Path:
    """Collect the same dates for every selected title, without filling any gaps."""
    output = settings.data_dir / "lab"
    output.mkdir(exist_ok=True, parents=True)
    roster = output / "forward-cohort.json"
    if not roster.exists():
        with duckdb.connect(str(settings.db_path), read_only=True) as db:
            selected = cohort(db)
        roster.write_text(json.dumps(selected, indent=2), encoding="utf-8")
    selected = json.loads(roster.read_text(encoding="utf-8"))
    client = WikimediaClient(settings)
    rows: list[tuple[str, date, int]] = []
    for i, (title, _) in enumerate(selected, 1):
        history = client.fetch_article_daily(title, START, END)
        rows.extend((title, r.date, r.views) for r in history.items if START <= r.date <= END)
        if i % 40 == 0:
            logging.info("Fetched %d/%d titles", i, len(selected))
    panel = pd.DataFrame(rows, columns=["article", "day", "views"])
    if panel.duplicated(["article", "day"]).any():
        raise ValueError("Duplicate article-day in user traffic")
    target = output / "forward.parquet"
    panel.to_parquet(target, index=False)
    test = panel[panel.day > CUTOFF]
    summary = {
        "source": "Wikimedia per-article/en.wikipedia/all-access/user, CC0",
        "first": str(START),
        "last": str(END),
        "selection_through": str(CUTOFF),
        "roster_sha256": hashlib.sha256(roster.read_bytes()).hexdigest(),
        "cohort": len(selected),
        "pages_with_observations": int(panel.article.nunique()),
        "observations": len(panel),
        "test_counts": len(test),
        "possible_test_counts": (END - CUTOFF).days * len(selected),
    }
    (output / "forward.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    logging.info("%s", summary)
    return target


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    collect(Settings())
