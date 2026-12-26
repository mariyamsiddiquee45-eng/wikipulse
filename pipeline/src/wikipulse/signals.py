"""Collect historical context for human-labelled spikes without editing the archive."""

import hashlib
import logging
from datetime import date, timedelta
from typing import Any
from urllib.parse import quote, urlencode

import duckdb
import pandas as pd

from wikipulse.client import ApiError, NotFoundError, WikimediaClient, WikimediaError
from wikipulse.config import Settings

logger = logging.getLogger(__name__)


def revision_counts(payload: dict[str, Any]) -> tuple[int, int] | None:
    """Incomplete or missing pages must not be treated as inactive pages."""
    if "continue" in payload or "error" in payload:
        return None
    pages = payload.get("query", {}).get("pages", [])
    if len(pages) != 1 or "pageid" not in pages[0]:
        return None
    revisions = pages[0].get("revisions", [])
    editors = {r["userid"] for r in revisions if r.get("userid")}
    return len(revisions), len(editors)


def _request(client: WikimediaClient, url: str) -> dict[str, Any]:
    key = hashlib.sha256(url.encode()).hexdigest()
    path = client.settings.cache_dir / "signals" / (key + ".json")
    try:
        return client.get_json(url, path)
    except NotFoundError:
        return {}
    except ApiError as exc:
        if exc.status in (403, 429):
            raise
        logger.warning("No signal for %s: status %s", key[:10], exc.status)
        return {}


def _edits(client: WikimediaClient, article: str, day: date) -> tuple[int, int] | None:
    params = urlencode(
        dict(
            action="query",
            prop="revisions",
            titles=article,
            rvprop="ids|timestamp|userid",
            rvlimit=500,
            rvstart=f"{day}T23:59:59Z",
            rvend=f"{day}T00:00:00Z",
            format="json",
            formatversion=2,
        )
    )
    response = _request(client, "https://en.wikipedia.org/w/api.php?" + params)
    if "error" in response:
        raise WikimediaError(f"Revision endpoint: {response['error'].get('code')}")
    return revision_counts(response)


def _devices(
    client: WikimediaClient, article: str, day: date, views: int, past: dict[date, int]
) -> tuple[float | None, float | None]:
    start = day - timedelta(days=28)
    url = (
        f"{client.settings.pageviews_base_url}/metrics/pageviews/per-article/"
        f"en.wikipedia/desktop/user/{quote(article, safe='')}/daily/{start:%Y%m%d}/{day:%Y%m%d}"
    )
    data = _request(client, url)
    counts = {date.fromisoformat(r["timestamp"][:8]): r["views"] for r in data.get("items", [])}
    if day not in counts or not 0 <= counts[day] <= views or views <= 0:
        return None, None
    share = counts[day] / views
    matched = [d for d in counts if start <= d < day and counts[d] <= past.get(d, -1)]
    total = sum(past[d] for d in matched)
    change = (
        share - sum(counts[d] for d in matched) / total if total and len(matched) >= 7 else None
    )
    return share, change


def collect(settings: Settings) -> None:
    """Use a stable, label-blind sampling order and publish only aggregate edit counts."""
    client = WikimediaClient(settings)
    target = settings.data_dir / "lab" / "revisions.parquet"
    target.parent.mkdir(exist_ok=True, parents=True)
    with duckdb.connect(str(settings.db_path), read_only=True) as db:
        rows = db.execute(
            """
            SELECT s.article,s.day,s.views,map_from_entries(list((a.day,a.views)))
            FROM spikes s JOIN read_csv_auto(?) l USING(spike_id,article)
            JOIN article_daily a ON a.article=s.article AND a.day BETWEEN s.day-28 AND s.day-1
            GROUP BY s.article,s.day,s.views ORDER BY md5(s.article || s.day::varchar)
        """,
            [str(settings.data_dir.parent / "labels" / "labels.csv")],
        ).fetchall()
    records = []
    for index, (article, day, views, past) in enumerate(rows, 1):
        revisions = _edits(client, article, day)
        share, change = _devices(client, article, day, views, past)
        records.append(
            {
                "article": article,
                "day": day,
                "edits": revisions[0] if revisions else None,
                "editors": revisions[1] if revisions else None,
                "desktop_share": share,
                "desktop_change": change,
            }
        )
        if index % 25 == 0 or index == len(rows):
            tmp = target.with_suffix(".tmp")
            pd.DataFrame(records).to_parquet(tmp, index=False)
            tmp.replace(target)
            logger.info("Observed %s of %s labelled days", index, len(rows))


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    collect(Settings())
